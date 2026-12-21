"""Strict live consumer. No standalone fallback and no re-enqueue on uncertainty."""
from __future__ import annotations

import json
from types import SimpleNamespace
import time

from agent.async_utils import safe_schedule_threadsafe
from cron.alert_probe import journal
from cron.alert_probe.model import Approval, handle, instant, payload
from cron.alert_probe.service import checked_route, current_home
from gateway.config import Platform, load_gateway_config
from gateway.delivery import DeliveryRouter, DeliveryTarget


# A reviewed adapter must opt into this exact contract for the logical platform.
# No installed adapter currently does. Never add this declaration without proving
# send() has no retry, split, fallback or incident side effect, and a final receipt.
CONTRACT = {"version": 1, "attempts": 1, "retry": False, "fallback": False,
            "split": False, "final_receipt": True}


async def send_once(row: dict, adapters, loop) -> dict:
    from cron.scheduler_delivery import (
        _live_route_metadata, _resolve_target_transport, _target_matches_origin)

    home = current_home()
    approval = Approval.parse(json.loads(row["approval_json"]))
    approval.check_window(time.time())
    job, target = checked_route(home, approval)
    if job != json.loads(row["route_json"]):
        raise ValueError("origin routing changed after reservation")
    platform = Platform(target["platform"])
    config = load_gateway_config()
    resolved, error = _resolve_target_transport(job, platform, platform.value, target, adapters, config)
    if error or not resolved or resolved[0] is None:
        raise ValueError("live origin transport unavailable")
    transport, _pconfig, adapter, target_adapters = resolved
    contracts = getattr(adapter, "cron_alert_probe_contracts", {})
    if contracts.get(platform.value) != CONTRACT:
        raise ValueError("live adapter has no reviewed single-attempt probe contract")
    origin = job.get("origin") or {}
    origin_target = _target_matches_origin(origin, platform.value, target["chat_id"], None)
    t = SimpleNamespace(job=job, platform=platform, chat_id=target["chat_id"], thread_id=None,
                        runtime_adapter=adapter, loop=loop, notify_delivery=True, origin=origin,
                        origin_target=origin_target, is_relay=transport.is_relay,
                        origin_user_id=origin.get("user_id") if origin_target else None)
    thread, metadata, _media = _live_route_metadata(t)
    metadata.update({"cron_probe_id": row["probe_id"], "execution_id": row["execution_id"],
                     "cron_probe_created_at": row["created_at"], "cron_probe_attempts": 1})
    router = DeliveryRouter(config, target_adapters)
    approval.check_window(time.time())
    if journal.by_execution(home, row["execution_id"])["state"] != "attempting":
        raise ValueError("attempt was fenced before transport")
    result = await router._deliver_to_platform(
        DeliveryTarget(platform=platform, chat_id=target["chat_id"], thread_id=thread),
        payload(row["probe_id"], row["origin_job_id"], row["execution_id"], row["created_at"]),
        metadata, transport=transport)
    get = result.get if isinstance(result, dict) else lambda key, default=None: getattr(result, key, default)
    raw = get("raw_response")
    # Neither generic success nor queued counts. Contract requires a persisted FINAL
    # delivery handle returned by the adapter. Never fabricate a message_id or receipt.
    if (get("success") is not True or not isinstance(raw, dict)
            or raw.get("delivery_status") != "delivered"
            or raw.get("probe_id") != row["probe_id"]
            or raw.get("execution_id") != row["execution_id"]):
        raise ValueError("transport has no correlated final delivery receipt")
    delivery_ref = handle(raw.get("delivery_ref"), "dlv")
    finished_at = instant(raw.get("delivered_at"))
    if not row["created_at"] <= finished_at <= time.time():
        raise ValueError("invalid final receipt time")
    message_id = get("message_id")
    if message_id is not None and (not isinstance(message_id, str) or not message_id):
        raise ValueError("invalid optional native message reference")
    return {"delivery_ref": delivery_ref, "message_id": message_id, "finished_at": finished_at}


def deliver_queued(job: dict, content: str, adapters, loop, *, for_failure: bool) -> str | None:
    home = current_home()
    execution_id = job.get("_alert_probe")
    claimed = False
    try:
        handle(execution_id, "probeexec")
        row = journal.by_execution(home, execution_id)
        expected = {"id": execution_id, "execution_id": execution_id, "deliver": "local",
                    "failure_deliver": "local", "_alert_probe": execution_id}
        if job != expected or content != "" or for_failure != (row["lane"] == "failure"):
            raise ValueError("invalid queued probe")
        if adapters is None or loop is None or not loop.is_running():
            raise ValueError("live consumer required")
        if not journal.transition(home, execution_id, "queued", "attempting"):
            raise ValueError("probe was already consumed or cancelled")
        claimed = True
        # The future is never resubmitted. Timeout is uncertain; do not cancel/kill it,
        # and never accept its late result automatically.
        future = safe_schedule_threadsafe(send_once(row, adapters, loop), loop)
        result = future.result(timeout=30)
        if not journal.transition(home, execution_id, "attempting", "delivered", **result):
            raise ValueError("probe outcome requires operator review")
        return None
    except Exception:
        # No raw exception/platform result is printed or returned to queue/log consumers.
        if claimed:
            try:
                journal.transition(home, execution_id, "attempting", "review")
            except Exception:
                pass  # The durable attempting reservation still forbids replay.
        return "probe blocked or uncertain; operator review required; never retry"
