"""Synthetic owner lifecycle: no listener, child process, session or secret files."""

import asyncio
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from gateway.config import Platform
from plugins.platforms.whatsapp.adapter import WhatsAppAdapter
from plugins.platforms.whatsapp.bridge_maintenance import (
    Launch, MaintenanceDenied, OwnerMaintenance, bridge_argv, is_held,
)

from plugins.platforms.whatsapp.bridge_maintenance_control import Mailbox
from plugins.platforms.whatsapp.bridge_queue_proof import require_queue_proof

HOLD = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
INSTANCE = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
SOURCE = "a" * 16


@pytest.fixture
def harness(tmp_path):
    owner = WhatsAppAdapter.__new__(WhatsAppAdapter)
    owner._running, owner._shutting_down = True, False
    owner._fatal_error_code = owner._fatal_error_message = None
    owner.platform = Platform.WHATSAPP
    owner._bridge_port = 3000
    owner._bridge_token = "SYNTHETIC_ONLY"
    owner._session_path = Path("/SYNTHETIC_SESSION")
    owner._bridge_log_fh = object()
    owner._poll_task = None
    owner._http_session = SimpleNamespace(close=AsyncMock())
    owner._terminate_bridge = MagicMock()
    owner._attach_to_bridge = MagicMock()
    owner._notify_fatal_error = AsyncMock()
    owner._bridge_url = lambda path: path
    owner.gateway_runner = SimpleNamespace(adapters={owner.platform: owner}, _failed_platforms={})
    old, new = MagicMock(), MagicMock()
    old.poll.return_value = new.poll.return_value = None
    old.wait.side_effect = lambda timeout: setattr(old.poll, "return_value", -15)
    owner._bridge_process = old
    policy = tmp_path / "policy.json"
    policy.write_text('{"chats":{"INITIAL":"SYNTHETIC_A"}}')
    policy.chmod(0o600)
    launch = Launch.snapshot(["NODE", "BRIDGE", "--owner-policy", str(policy)], {"SCOPE": "ORIGINAL"}, 0o077)
    control = OwnerMaintenance(owner, launch, MagicMock(return_value=new), MagicMock(),
                               MagicMock(return_value=SOURCE), MagicMock(return_value=[]), AsyncMock(),
                               queue_proof=AsyncMock())
    owner._maintenance = control
    return SimpleNamespace(owner=owner, control=control, old=old, new=new)


def run(coro):
    return asyncio.run(coro)


def held(h):
    assert run(h.control.request("hold", HOLD)) == {"held": True, "phase": "stopped"}


def proof(instance=INSTANCE, **changes):
    value = dict(company="mensura", connected=True, number_bound=True, authenticated_owner=True,
                 owner_instance=instance, observed_at=datetime.now(timezone.utc).isoformat())
    value.update(changes)
    return {"ok": True, "status": value}


class Response:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def json(self):
        return self.payload


@pytest.fixture
def transport(harness):
    h = harness
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    session.post.return_value = Response(proof())
    h.control.authenticate.return_value = (True, dict(status="connected", session=str(h.owner._session_path), scriptHash=SOURCE, ownerPolicyHash=h.control.launch.policy.digest))
    with patch("plugins.platforms.whatsapp.bridge_maintenance.aiohttp.ClientSession", return_value=session):
        yield session


def test_policy_forwarded_and_required_for_maintenance():
    extra = {"owner_policy": "/SYNTHETIC_POLICY", "bridge_maintenance_enabled": True}
    args = bridge_argv("NODE", "BRIDGE", 3000, "SESSION", "MODE", extra)
    assert args[-2:] == ["--owner-policy", "/SYNTHETIC_POLICY"]
    assert "--owner-policy" not in bridge_argv("NODE", "BRIDGE", 3000, "SESSION", "MODE", {})
    for bad in ["relative", "", 3, "/BAD\nVALUE"]:
        with pytest.raises(MaintenanceDenied):
            bridge_argv("N", "B", 3000, "S", "M", {"owner_policy": bad})
    with pytest.raises(MaintenanceDenied):
        bridge_argv("N", "B", 3000, "S", "M", {"bridge_maintenance_enabled": True})


def test_preservation_requires_explicit_maintenance_policy():
    extra = {"owner_policy": "/SYNTHETIC_POLICY", "bridge_maintenance_enabled": True,
             "queue_archive_directory": "/SYNTHETIC_ARCHIVE"}
    assert bridge_argv("N", "B", 3000, "S", "M", extra)[-2:] == ["--queue-archive", "/SYNTHETIC_ARCHIVE"]
    for bad in ["relative", "", 3, "/BAD\nVALUE"]:
        with pytest.raises(MaintenanceDenied):
            bridge_argv("N", "B", 3000, "S", "M", dict(extra, queue_archive_directory=bad))
    with pytest.raises(MaintenanceDenied):
        bridge_argv("N", "B", 3000, "S", "M", dict(extra, bridge_maintenance_enabled=False))


def test_no_preservation_proof_means_no_child_termination(harness):
    h = harness
    h.control.queue_proof = require_queue_proof
    with pytest.raises(MaintenanceDenied):
        run(h.control.request("hold", HOLD))
    h.old.terminate.assert_not_called()
    h.old.kill.assert_not_called()


@pytest.mark.parametrize("change", [{"durable":False}, {"transport_enabled":True},
                         {"replay_enabled":True}, {"bytes":-1}, {"records":True},
                         {"chain_sha256":"invalid"}, {"extra":"field"}])
def test_queue_receipt_invalid_is_denied_after_authenticated_wait(harness, transport, change):
    h = harness
    h.control.launch = Launch.snapshot(["NODE", "BRIDGE", "--owner-policy", h.control.launch.policy.original, "--queue-archive", "/SYNTHETIC_ARCHIVE"], {}, 0o077)
    receipt = dict(state="preserving_only", durable=True, records=1, bytes=1,
                   chain_sha256="a"*64, transport_enabled=False, replay_enabled=False)
    receipt.update(change)
    health = dict(scriptHash=SOURCE, ownerPolicyHash=h.control.launch.policy.digest, queueArchive=receipt)
    h.control.authenticate.return_value = (True, health)
    with pytest.raises(MaintenanceDenied):
        run(require_queue_proof(h.control))
    h.old.terminate.assert_not_called()


def test_queue_receipt_accepted_without_retaining_payload(harness, transport):
    h = harness
    h.control.launch = Launch.snapshot(["NODE", "BRIDGE", "--owner-policy", h.control.launch.policy.original, "--queue-archive", "/SYNTHETIC_ARCHIVE"], {}, 0o077)
    receipt = dict(state="preserving_only", durable=True, records=1, bytes=1,
                   chain_sha256="a"*64, transport_enabled=False, replay_enabled=False)
    h.control.authenticate.return_value = (True, dict(scriptHash=SOURCE,
        ownerPolicyHash=h.control.launch.policy.digest, queueArchive=receipt))
    run(require_queue_proof(h.control))
    assert h.control.queue_receipt == receipt
    assert h.control.queue_receipt is not receipt


def test_real_queue_gate_stops_only_after_receipt_and_never_releases(harness, transport):
    h = harness
    h.control.launch = Launch.snapshot(["NODE", "BRIDGE", "--owner-policy", h.control.launch.policy.original,
                                       "--queue-archive", "/SYNTHETIC_ARCHIVE"], {}, 0o077)
    h.control.queue_proof = require_queue_proof
    receipt = dict(state="preserving_only", durable=True, records=1, bytes=1,
                   chain_sha256="a"*64, transport_enabled=False, replay_enabled=False)
    h.control.authenticate.return_value = (True, dict(scriptHash=SOURCE,
        ownerPolicyHash=h.control.launch.policy.digest, queueArchive=receipt))
    held(h)
    assert h.control.queue_receipt == receipt
    h.owner._terminate_bridge.assert_called_once_with(force=False)
    with pytest.raises(MaintenanceDenied):
        run(h.control._release())


@pytest.mark.parametrize("health", [None, [], {}, {"queueArchive":None}])
def test_malformed_health_is_denied(harness, transport, health):
    h = harness
    h.control.launch = Launch.snapshot(["NODE", "BRIDGE", "--owner-policy", h.control.launch.policy.original,
                                       "--queue-archive", "/SYNTHETIC_ARCHIVE"], {}, 0o077)
    h.control.authenticate.return_value = (True, health)
    with pytest.raises(MaintenanceDenied):
        run(require_queue_proof(h.control))


def test_queue_receipt_rechecks_policy_after_last_wait(harness, transport):
    h = harness
    h.control.launch = Launch.snapshot(["NODE", "BRIDGE", "--owner-policy", h.control.launch.policy.original, "--queue-archive", "/SYNTHETIC_ARCHIVE"], {}, 0o077)
    async def invalidate(*args):
        Path(h.control.launch.policy.original).write_text("CHANGED")
        return True, {}
    h.control.authenticate.side_effect = invalidate
    with pytest.raises(MaintenanceDenied):
        run(require_queue_proof(h.control))
    h.old.terminate.assert_not_called()


def test_launch_owns_immutable_snapshot():
    env, argv = {"SCOPE": "ORIGINAL"}, ["NODE", "BRIDGE"]
    launch = Launch.snapshot(argv, env, 0o077)
    env["SCOPE"], argv[0] = "CHANGED", "OTHER"
    assert launch.env["SCOPE"] == "ORIGINAL" and launch.argv[0] == "NODE"
    with pytest.raises(TypeError):
        launch.env["SCOPE"] = "CHANGED"


def test_hold_fences_before_cancel_close_and_signal(harness):
    h = harness
    seen = []
    async def close():
        seen.append(is_held(h.owner))
    h.owner._http_session.close.side_effect = close
    h.owner._terminate_bridge.side_effect = lambda **kw: seen.append(is_held(h.owner))
    held(h)
    assert seen == [True, True]
    assert h.owner._http_session is None and h.owner._running
    h.owner._terminate_bridge.assert_called_once_with(force=False)
    assert run(h.owner._check_managed_bridge_exit()) is None
    h.owner._notify_fatal_error.assert_not_called()
    assert h.owner.gateway_runner._failed_platforms == {}
    with pytest.raises(MaintenanceDenied):
        h.owner._bridge_req("post", "send", 1)
    assert run(h.owner._bridge_unavailable()) == "Bridge maintenance hold"


def test_hold_cancels_poll_before_signal(harness):
    h = harness
    async def scenario():
        entered, cancelled = asyncio.Event(), asyncio.Event()
        async def poll():
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        h.owner._poll_task = asyncio.create_task(poll())
        await entered.wait()
        h.owner._terminate_bridge.side_effect = lambda **kw: cancelled.is_set() or pytest.fail("poll still running")
        await h.control.request("hold", HOLD)
    run(scenario())


@pytest.mark.parametrize("change", ["fatal", "queued", "replaced", "secondary", "shutdown", "external"])
def test_unsafe_owner_refused_without_signal(harness, change):
    h = harness
    if change == "fatal": h.owner._fatal_error_message = "SYNTHETIC_FAILURE"
    if change == "queued": h.owner.gateway_runner._failed_platforms[h.owner.platform] = {}
    if change == "replaced": h.owner.gateway_runner.adapters[h.owner.platform] = object()
    if change == "secondary": h.owner._runtime_status_platform_key = "SECONDARY"
    if change == "shutdown": h.owner._shutting_down = True
    if change == "external": h.owner._bridge_process = None
    with pytest.raises(MaintenanceDenied): run(h.control.request("hold", HOLD))
    h.owner._terminate_bridge.assert_not_called()
    h.control.spawn.assert_not_called()


def test_timeout_retains_hold_and_never_spawns(harness):
    h = harness
    h.old.wait.side_effect = subprocess.TimeoutExpired("SYNTHETIC", 5)
    with pytest.raises(MaintenanceDenied): run(h.control.request("hold", HOLD))
    assert h.control.held and h.control.phase == "holding"
    with pytest.raises(MaintenanceDenied): run(h.control.request("release", HOLD))
    h.control.spawn.assert_not_called()


def test_full_lifecycle_requires_separate_release(harness, transport):
    h = harness
    held(h)
    result = run(h.control.request("respawn", HOLD, expected_hash=SOURCE))
    assert result == {"held": True, "phase": "ready_held"}
    h.owner._attach_to_bridge.assert_not_called()
    args = h.control.spawn.call_args.args
    assert args[0] == list(h.control.launch.argv)
    assert args[0][-4:] == ["--owner-policy", h.control.launch.policy.copy,
                            "--owner-policy-sha256", h.control.launch.policy.digest]
    assert args[2] == {"SCOPE": "ORIGINAL"}
    h.control.record.assert_called_once_with(h.new)
    assert run(h.control.request("release", HOLD)) == {"held": False, "phase": "running"}
    h.owner._attach_to_bridge.assert_called_once_with(h.new)
    assert transport.post.call_args.kwargs["json"] == {"op": "status"}
    assert transport.post.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("reason", ["listener", "drift", "wrong_hold", "alive"])
def test_respawn_refuses_unsafe_preconditions(harness, reason):
    h = harness
    held(h)
    if reason == "listener": h.control.listeners.return_value = [42]
    if reason == "drift": h.control.source_hash.return_value = "b" * 16
    if reason == "alive": h.old.poll.return_value = None
    with pytest.raises(MaintenanceDenied):
        run(h.control.request("respawn", INSTANCE if reason == "wrong_hold" else HOLD, expected_hash=SOURCE))
    assert h.control.held
    h.control.spawn.assert_not_called()


@pytest.mark.parametrize("field,value", [("connected", False), ("number_bound", False),
    ("authenticated_owner", False), ("company", "OTHER"),
    ("observed_at", (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()),
    ("observed_at", (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat())])
def test_bad_final_proof_keeps_hold(harness, transport, field, value):
    h = harness
    held(h)
    run(h.control.request("respawn", HOLD, expected_hash=SOURCE))
    transport.post.return_value = Response(proof(**{field: value}))
    with pytest.raises(MaintenanceDenied): run(h.control.request("release", HOLD))
    assert h.control.held
    h.owner._attach_to_bridge.assert_not_called()


def test_authentication_failure_never_discloses_bearer(harness, transport):
    h = harness
    h.control.expected_hash = SOURCE
    h.control.authenticate.return_value = (False, None)
    with pytest.raises(MaintenanceDenied): run(h.control._proof())
    transport.post.assert_not_called()


def test_identity_change_and_watcher_race_refuse_release(harness, transport):
    h = harness
    held(h)
    run(h.control.request("respawn", HOLD, expected_hash=SOURCE))
    transport.post.return_value = Response(proof(instance=HOLD))
    with pytest.raises(MaintenanceDenied): run(h.control.request("release", HOLD))
    transport.post.return_value = Response(proof())
    async def raced(*args):
        h.owner.gateway_runner._failed_platforms[h.owner.platform] = {}
        return INSTANCE
    h.control._proof = raced
    with pytest.raises(MaintenanceDenied): run(h.control.request("release", HOLD))
    assert h.control.held
    h.owner._attach_to_bridge.assert_not_called()


def test_respawn_rechecks_watcher_after_port_inspection(harness):
    h = harness
    held(h)
    def raced(port):
        h.owner.gateway_runner._failed_platforms[h.owner.platform] = {}
        return []
    h.control.listeners.side_effect = raced
    with pytest.raises(MaintenanceDenied): run(h.control.request("respawn", HOLD, expected_hash=SOURCE))
    h.control.spawn.assert_not_called()
    assert h.control.held


def test_unowned_policy_bridge_is_not_adopted(harness):
    h = harness
    h.owner.config = SimpleNamespace(extra={"owner_policy": "/SYNTHETIC_POLICY"})
    assert h.owner._adopted_config_matches() is False


# Independent-review counterproofs: synthetic files, child and HTTP only.
def test_changed_policy_must_not_reach_respawn(harness, transport, tmp_path):
    h = harness
    policy = tmp_path / "synthetic-policy.json"
    policy.write_text('{"chats":{"INITIAL":"SYNTHETIC_A"}}')
    policy.chmod(0o600)
    argv = bridge_argv("NODE", "BRIDGE", 3000, "SESSION", "MODE", {"owner_policy": str(policy)})
    h.control.launch = Launch.snapshot(argv, {"SCOPE": "SYNTHETIC"}, 0o077)
    held(h)
    policy.write_text('{"chats":{"INITIAL":"SYNTHETIC_A","NEW_SCOPE":"SYNTHETIC_B"}}')
    with pytest.raises(MaintenanceDenied):
        run(h.control.request("respawn", HOLD, expected_hash=SOURCE))
    assert h.control.held and h.control.phase == "stopped"
    h.control.spawn.assert_not_called()


def test_failed_mailbox_does_not_abort_real_disconnect(harness, tmp_path):
    h = harness
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    box = Mailbox(str(directory))
    h.owner._maintenance_mailbox = box
    h.owner._release_platform_lock = MagicMock()
    h.owner._mark_disconnected = MagicMock()
    h.owner._close_bridge_log = MagicMock()
    h.owner._http_session.closed = False
    async def scenario():
        box._write = MagicMock(side_effect=OSError("SYNTHETIC_IO_FAILURE"))
        box.task = asyncio.create_task(box.serve(h.control))
        try:
            await box.task
        except Exception:
            pass
        assert box.task.done()
        assert h.control.held and h.control.phase == "control_failed"
        with patch("plugins.platforms.whatsapp.adapter.asyncio.sleep", new=AsyncMock()), \
             patch("plugins.platforms.whatsapp.adapter._unlink_quietly"), \
             patch("plugins.platforms.whatsapp.adapter.release_process_group_once_empty"):
            await h.owner.disconnect()
    run(scenario())
    h.owner._terminate_bridge.assert_called()
    h.owner._release_platform_lock.assert_called_once()
    h.owner._close_bridge_log.assert_called_once()
    h.owner._mark_disconnected.assert_called_once()


def test_partial_hold_has_no_local_recovery(harness):
    h = harness
    h.owner._http_session.close.side_effect = OSError("SYNTHETIC_IO_FAILURE")
    with pytest.raises(MaintenanceDenied):
        run(h.control.request("hold", HOLD))
    assert h.control.held and h.control.phase == "holding"
    for op in ["hold", "respawn", "release"]:
        with pytest.raises(MaintenanceDenied):
            run(h.control.request(op, HOLD, **({"expected_hash": SOURCE} if op == "respawn" else {})))
    h.owner._terminate_bridge.assert_not_called()
    h.control.spawn.assert_not_called()


@pytest.mark.parametrize("change", ["copy_bytes", "copy_writable", "original_missing"])
def test_policy_snapshot_tampering_never_spawns(harness, change):
    h = harness
    policy = h.control.launch.policy
    held(h)
    if change == "original_missing":
        Path(policy.original).unlink()
    else:
        Path(policy.copy).chmod(0o600)
        if change == "copy_bytes":
            Path(policy.copy).write_text('{"chats":{"NEW_SCOPE":"SYNTHETIC_B"}}')
            Path(policy.copy).chmod(0o400)
    with pytest.raises(MaintenanceDenied):
        run(h.control.request("respawn", HOLD, expected_hash=SOURCE))
    assert h.control.held
    h.control.spawn.assert_not_called()


def test_child_policy_commitment_must_match(harness, transport):
    h = harness
    h.control.expected_hash = SOURCE
    h.control.authenticate.return_value[1]["ownerPolicyHash"] = "b" * 64
    with pytest.raises(MaintenanceDenied):
        run(h.control._proof())
    transport.post.assert_not_called()


def test_policy_rechecked_after_final_status_wait(harness, transport):
    h = harness
    h.control.expected_hash = SOURCE
    async def changed():
        Path(h.control.launch.policy.original).write_text('{"chats":{"NEW_SCOPE":"SYNTHETIC_B"}}')
        return proof()
    transport.post.return_value.json = changed
    with pytest.raises(MaintenanceDenied):
        run(h.control._proof())
    assert h.control.phase == "running"


def test_snapshot_bytes_are_frozen_and_copy_is_private(harness):
    policy = harness.control.launch.policy
    assert Path(policy.copy).read_bytes() == policy.data
    assert Path(policy.copy).stat().st_mode & 0o777 == 0o400
    assert Path(policy.copy).parent.stat().st_mode & 0o777 == 0o700
    with pytest.raises(AttributeError):
        policy.data += b"CHANGED"
    assert "SYNTHETIC_A" not in repr(policy)
