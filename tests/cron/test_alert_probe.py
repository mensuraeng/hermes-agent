"""Synthetic queue -> real cron resolver/router -> fake transport -> human receipt."""
from __future__ import annotations

import argparse
import asyncio
from copy import deepcopy
import json
import socket
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from cron import delivery_queue as queue
from cron.alert_probe import cli, delivery, journal, service
from cron.scheduler_delivery import _deliver_result
from gateway.config import GatewayConfig, Platform, PlatformConfig


class FakeAdapter:
    cron_alert_probe_contracts = {"telegram": delivery.CONTRACT}

    def __init__(self):
        self.calls = []
        self.outcome = "delivered"
        self.message_id = None

    async def send(self, chat_id, content, metadata=None):
        self.calls.append((chat_id, content, metadata))
        if self.outcome == "exception":
            raise RuntimeError("private platform failure")
        return {"success": True, "message_id": self.message_id,
                "raw_response": {"delivery_status": self.outcome,
                                 "delivery_ref": "dlv_" + "d" * 32,
                                 "probe_id": metadata["cron_probe_id"],
                                 "execution_id": metadata["execution_id"],
                                 "delivered_at": time.time()}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    (home / "cron").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(queue, "DELIVERY_DB", home / "cron" / "deliveries.db")
    job = {"id": "a990438df230", "deliver": "origin",
           "origin": {"platform": "telegram", "chat_id": "101", "scope_id": "scope-synthetic"},
           "failure_deliver": "telegram:202", "script": "FORBIDDEN", "prompt": "NEVER RUN",
           "next_run_at": "2026-12-22T13:00:00Z", "last_run_at": None,
           "enabled": True, "pending_slot": None, "state": "scheduled"}
    store = home / "cron" / "jobs.json"
    store.write_text(json.dumps({"jobs": [job]}))
    now = time.time()
    approval = {"probe_id": "probe_" + "1" * 32, "approval_ref": "apr_" + "a" * 32,
                "job_id": job["id"], "lane": "normal", "home": str(home),
                "valid_from": now - 1, "valid_until": now + 119,
                "approved_by": "leonard", "recipient_role": "ale", "target_kind": "operator_dm",
                "target": {"platform": "telegram", "chat_id": "101", "thread_id": None}}
    config = GatewayConfig(platforms={Platform.TELEGRAM: PlatformConfig(enabled=True)})
    monkeypatch.setattr(delivery, "load_gateway_config", lambda: config)
    monkeypatch.setattr("gateway.config.load_gateway_config", lambda: config)
    adapter = FakeAdapter()

    def forbidden(*_args, **_kwargs):
        raise AssertionError("job execution or network is forbidden in synthetic tests")

    monkeypatch.setattr("cron.scheduler.run_job", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    return SimpleNamespace(home=home, store=store, approval=approval, job=job,
                           adapter=adapter, adapters={Platform.TELEGRAM: adapter})


@pytest.fixture
def loop():
    event_loop = asyncio.new_event_loop()
    ready = threading.Event()
    event_loop.call_soon(ready.set)
    thread = threading.Thread(target=event_loop.run_forever)
    thread.start()
    assert ready.wait(5)
    yield event_loop
    event_loop.call_soon_threadsafe(event_loop.stop)
    thread.join(5)
    assert not thread.is_alive()
    event_loop.close()


def consume(env, loop):
    return queue.drain(lambda job, text, failed: _deliver_result(
        job, text, env.adapters, loop, for_failure=failed))


def receipt(row):
    return {"probe_id": row["probe_id"], "execution_id": row["execution_id"],
            "delivery_ref": row["delivery_ref"], "ack_ref": "ack_" + "b" * 32,
            "received_by": "ale", "received_at": time.time()}


@pytest.mark.parametrize("lane", ["normal", "failure"])
@pytest.mark.parametrize("native_message_id", [None, "synthetic-native-id"])
def test_e2e_same_route_delivery_receipt_ack_once_and_no_job_body(env, loop, lane, native_message_id):
    env.approval["lane"] = lane
    env.approval["target"]["chat_id"] = "202" if lane == "failure" else "101"
    env.adapter.message_id = native_message_id
    original = env.store.read_bytes()
    before = set(env.home.rglob("*"))
    assert service.preflight(env.approval)["read_only"]
    assert set(env.home.rglob("*")) == before
    queued = service.submit(env.approval)
    assert queued["state"] == "queued" and queued["delivery_ref"] is None
    assert consume(env, loop) == 1
    delivered = journal.get(env.home, queued["probe_id"])
    assert delivered["state"] == "delivered"
    assert delivered["message_id"] == native_message_id  # optional, never invented
    chat, text, metadata = env.adapter.calls[0]
    assert chat == env.approval["target"]["chat_id"]
    assert "TESTE" in text and queued["probe_id"] in text and queued["execution_id"] in text
    assert "NEVER RUN" not in text and "FORBIDDEN" not in text
    assert metadata["job_id"] == env.job["id"]
    assert metadata["execution_id"] == queued["execution_id"]
    assert metadata["cron_probe_created_at"] == queued["created_at"]
    if lane == "normal":
        assert metadata["scope_id"] == env.job["origin"]["scope_id"]
    assert service.acknowledge(receipt(delivered))["state"] == "confirmed"
    assert consume(env, loop) == 0
    with pytest.raises(sqlite3.IntegrityError):
        service.submit(env.approval)
    # A new correlation cannot reuse the same one-shot authorization.
    reused = deepcopy(env.approval)
    reused["probe_id"] = "probe_" + "2" * 32
    with pytest.raises(sqlite3.IntegrityError):
        service.submit(reused)
    assert len(env.adapter.calls) == 1
    assert env.store.read_bytes() == original  # schedule, body, enablement, outcome unchanged
    assert not (env.home / "cron" / "executions.sqlite").exists()
    exported = journal.public(journal.get(env.home, queued["probe_id"]))
    assert "chat_id" not in json.dumps(exported) and "message_id" not in exported
    print(json.dumps({"mode": "synthetic", "lane": lane, "accepted": exported["accepted"],
                      "attempts": len(env.adapter.calls), "job_unchanged": True,
                      "native_message_id_provided": native_message_id is not None}))


@pytest.mark.parametrize("outcome", ["queued", "ok", "unknown", "exception"])
def test_nonfinal_or_uncertain_delivery_is_never_accepted_or_retried(env, loop, outcome):
    env.adapter.outcome = outcome
    row = service.submit(env.approval)
    consume(env, loop)
    assert journal.get(env.home, row["probe_id"])["state"] == "review"
    assert queue.get_status(row["execution_id"])["status"] == "failed"
    assert consume(env, loop) == 0 and len(env.adapter.calls) == 1
    forged = {**receipt(row), "delivery_ref": "dlv_" + "d" * 32}
    with pytest.raises(ValueError):
        service.acknowledge(forged)


def test_unsupported_installed_adapter_and_cancelled_probe_never_send(env, loop):
    env.adapter.cron_alert_probe_contracts = {}
    row = service.submit(env.approval)
    consume(env, loop)
    assert env.adapter.calls == []
    assert journal.get(env.home, row["probe_id"])["state"] == "review"
    env.approval.update(probe_id="probe_" + "2" * 32, approval_ref="apr_" + "b" * 32)
    row = service.submit(env.approval)
    assert service.cancel(row["probe_id"])["state"] == "cancelled"
    consume(env, loop)
    assert env.adapter.calls == []


@pytest.mark.parametrize("mutation", ["expired", "profile", "target", "group", "thread", "multi", "local"])
def test_preflight_fails_closed_without_writes(env, mutation):
    if mutation == "expired":
        env.approval["valid_from"] -= 300
        env.approval["valid_until"] -= 300
    elif mutation == "profile":
        env.approval["home"] += "/other"
    elif mutation == "target":
        env.approval["target"]["chat_id"] = "999"
    elif mutation == "group":
        env.approval["target_kind"] = "group"
    elif mutation == "thread":
        env.job["origin"]["thread_id"] = "named-topic"
        env.approval["target"]["thread_id"] = "named-topic"
    elif mutation == "multi":
        env.job["deliver"] = "telegram:101,telegram:202"
    else:
        env.job["deliver"] = "local"
    env.store.write_text(json.dumps({"jobs": [env.job]}))
    before = {p: p.read_bytes() for p in env.home.rglob("*") if p.is_file()}
    if mutation in ("expired", "profile", "group"):
        with pytest.raises(ValueError):
            service.preflight(env.approval)
    else:
        result = service.preflight(env.approval)
        assert not result["route_verified"] and not result["delivery_authorized"]
    assert before == {p: p.read_bytes() for p in env.home.rglob("*") if p.is_file()}


def test_route_change_after_queue_does_not_send(env, loop):
    row = service.submit(env.approval)
    env.job["origin"]["chat_id"] = "999"
    env.store.write_text(json.dumps({"jobs": [env.job]}))
    consume(env, loop)
    assert env.adapter.calls == []
    assert journal.get(env.home, row["probe_id"])["state"] == "review"


def test_timeout_is_review_and_late_unsent_future_is_fenced(env, loop, monkeypatch):
    saved = []

    class Timeout:
        def result(self, timeout):
            raise TimeoutError("synthetic timeout; no wait")

    def defer(coroutine, event_loop):
        saved.append(coroutine)
        return Timeout()

    monkeypatch.setattr(delivery, "safe_schedule_threadsafe", defer)
    row = service.submit(env.approval)
    consume(env, loop)
    assert journal.get(env.home, row["probe_id"])["state"] == "review"
    # A late coroutine that has NOT reached transport must abort, not deliver.
    with pytest.raises(ValueError, match="fenced"):
        asyncio.run(saved[0])
    assert env.adapter.calls == []
    assert consume(env, loop) == 0


def test_multiplex_profile_a_b_a_carries_home_into_send_coroutine(env, loop, tmp_path, monkeypatch):
    from cron.scheduler_provider import _profile_cron_scope
    from agent.secret_scope import set_multiplex_active

    other = tmp_path / "other"
    (other / "cron").mkdir(parents=True)
    (other / "cron" / "jobs.json").write_bytes(env.store.read_bytes())
    monkeypatch.setattr(queue, "DELIVERY_DB", None)
    approvals = [deepcopy(env.approval) for _ in range(2)]
    approvals[1].update(home=str(other), probe_id="probe_" + "2" * 32,
                        approval_ref="apr_" + "b" * 32)
    set_multiplex_active(True)
    try:
        with _profile_cron_scope(env.home):
            first = service.submit(approvals[0])
        with _profile_cron_scope(other):
            second = service.submit(approvals[1])
            assert consume(env, loop) == 1
            assert journal.get(other, second["probe_id"])["state"] == "delivered"
        with _profile_cron_scope(env.home):
            assert consume(env, loop) == 1
            assert journal.get(env.home, first["probe_id"])["state"] == "delivered"
            assert consume(env, loop) == 0
        assert len(env.adapter.calls) == 2
    finally:
        set_multiplex_active(False)


def test_reserved_crash_gap_is_not_reenqueued_and_queue_envelope_is_inert(env, monkeypatch):
    def crash(*args, **kwargs):
        raise OSError("synthetic enqueue failure")
    monkeypatch.setattr(queue, "enqueue", crash)
    with pytest.raises(OSError):
        service.submit(env.approval)
    with pytest.raises(sqlite3.IntegrityError):
        service.submit(env.approval)
    assert journal.get(env.home, env.approval["probe_id"])["state"] == "queued"
    assert env.adapter.calls == []


def test_consumed_attempt_cannot_be_resubmitted_even_if_queue_replayed(env, loop):
    row = service.submit(env.approval)
    queued = queue.get_status(row["execution_id"])
    job = json.loads(queued["job_json"])
    assert job["deliver"] == job["failure_deliver"] == "local"
    consume(env, loop)
    assert _deliver_result(job, "", env.adapters, loop) is not None
    assert len(env.adapter.calls) == 1
    assert journal.get(env.home, row["probe_id"])["state"] == "delivered"


@pytest.mark.parametrize("field", ["probe_id", "delivery_ref", "ack_ref"])
@pytest.mark.parametrize("bad", ["+5511999999999", "synthetic@example.invalid", "https://example.invalid/", "free text"])
def test_private_identifiers_are_not_public_handles(env, loop, field, bad):
    row = service.submit(env.approval)
    consume(env, loop)
    delivered = journal.get(env.home, row["probe_id"])
    ack = receipt(delivered)
    ack[field] = bad
    with pytest.raises(ValueError):
        service.acknowledge(ack)
    # Malformed persisted handles fail on both reread and public export.
    corrupt = {**delivered, field: bad}
    with pytest.raises(ValueError):
        journal.public(corrupt)
    with journal.connect(env.home) as db:
        db.execute(f"UPDATE probes SET {field}=?", (bad,))
    with pytest.raises(ValueError):
        journal.by_execution(env.home, row["execution_id"])


@pytest.mark.parametrize("state,missing", [("delivered", "delivery_ref"), ("delivered", "finished_at"),
                                         ("confirmed", "delivery_ref"), ("confirmed", "ack_ref"),
                                         ("confirmed", "ack_at"), ("confirmed", "finished_at")])
def test_missing_mandatory_final_or_human_reference_fails_closed(env, loop, state, missing):
    row = service.submit(env.approval)
    consume(env, loop)
    final = journal.get(env.home, row["probe_id"])
    if state == "confirmed":
        service.acknowledge(receipt(final))
    final = journal.get(env.home, row["probe_id"])
    corrupt = {**final, missing: None}
    with pytest.raises(ValueError):
        journal.public(corrupt)
    with journal.connect(env.home) as db:
        db.execute(f"UPDATE probes SET {missing}=NULL")
    with pytest.raises(ValueError):
        journal.get(env.home, row["probe_id"])


def test_cli_private_files_and_redacted_failure(env, tmp_path, capsys):
    parser = argparse.ArgumentParser()
    from hermes_cli.subcommands.cron import build_cron_parser
    from hermes_cli.cron import cron_command
    build_cron_parser(parser.add_subparsers(), cmd_cron=cron_command)
    source = tmp_path / "approval.json"
    source.write_text(json.dumps(env.approval))
    source.chmod(0o600)
    args = parser.parse_args(["cron", "probe-alert", "preflight", "--approval-file", str(source)])
    assert cron_command(args) == 0
    assert json.loads(capsys.readouterr().out)["read_only"]
    source.chmod(0o644)
    assert cron_command(args) == 2
    output = capsys.readouterr().out
    assert "101" not in output and str(source) not in output
    assert not journal.path(env.home).exists()


def test_expiry_after_queue_does_not_send(env, loop, monkeypatch):
    row = service.submit(env.approval)
    monkeypatch.setattr(delivery.time, "time", lambda: env.approval["valid_until"] + 1)
    consume(env, loop)
    assert env.adapter.calls == []
    assert journal.get(env.home, row["probe_id"])["state"] == "review"


@pytest.mark.parametrize("field", ["probe_id", "execution_id", "delivery_ref", "delivered_at"])
def test_uncorrelated_or_missing_final_receipt_is_not_accepted(env, loop, field):
    original = env.adapter.send

    async def corrupt(*args, **kwargs):
        result = await original(*args, **kwargs)
        result["raw_response"][field] = None
        return result

    env.adapter.send = corrupt
    row = service.submit(env.approval)
    consume(env, loop)
    assert journal.get(env.home, row["probe_id"])["state"] == "review"
    assert len(env.adapter.calls) == 1 and consume(env, loop) == 0


@pytest.mark.parametrize("field", ["finished_at", "ack_at"])
def test_persisted_receipt_time_order_fails_closed(env, loop, field):
    row = service.submit(env.approval)
    consume(env, loop)
    delivered = journal.get(env.home, row["probe_id"])
    service.acknowledge(receipt(delivered))
    with journal.connect(env.home) as db:
        db.execute(f"UPDATE probes SET {field}=?", (row["created_at"] - 1,))
    with pytest.raises(ValueError):
        journal.public(journal.get(env.home, row["probe_id"]))


@pytest.mark.parametrize("lane", ["normal", "failure"])
def test_relay_transport_keeps_logical_platform_and_origin_route(env, loop, lane):
    env.approval["lane"] = lane
    env.approval["target"]["chat_id"] = "202" if lane == "failure" else "101"
    env.adapter.fronts_platform = lambda platform: platform == Platform.TELEGRAM
    logical = []

    async def send_for_platform(platform, chat_id, content, metadata=None):
        logical.append(platform)
        return await env.adapter.send(chat_id, content, metadata)

    env.adapter.send_for_platform = send_for_platform
    env.adapters = {Platform.RELAY: env.adapter}
    row = service.submit(env.approval)
    consume(env, loop)
    final = journal.get(env.home, row["probe_id"])
    assert final["state"] == "delivered" and logical == [Platform.TELEGRAM]
    assert env.adapter.calls[0][0] == env.approval["target"]["chat_id"]
    assert env.adapter.calls[0][2]["job_id"] == env.job["id"]
    assert service.acknowledge(receipt(final))["accepted"]
    assert consume(env, loop) == 0


@pytest.mark.parametrize("mutation", ["wrong_target", "thread", "local", "fanout"])
def test_submit_refuses_unapproved_or_unsupported_route_without_reservation(env, mutation):
    if mutation == "wrong_target":
        env.approval["target"]["chat_id"] = "999"
    elif mutation == "thread":
        env.job["origin"]["thread_id"] = "named-topic"
        env.approval["target"]["thread_id"] = "named-topic"
    elif mutation == "local":
        env.job["deliver"] = "local"
    else:
        env.job["deliver"] = "telegram:101,telegram:202"
    env.store.write_text(json.dumps({"jobs": [env.job]}))
    with pytest.raises(ValueError):
        service.submit(env.approval)
    assert not journal.path(env.home).exists() and env.adapter.calls == []
