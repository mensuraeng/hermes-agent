"""Delivery-only execution: no call to the job runner or job-store writer."""
from __future__ import annotations

import json
from pathlib import Path
import time

from hermes_constants import get_hermes_home
from cron import delivery_queue
from cron.alert_probe import journal
from cron.alert_probe.model import Approval, handle, instant, target_key


ROUTING_FIELDS = ("id", "deliver", "failure_deliver", "origin")


def current_home() -> Path:
    return get_hermes_home().resolve()


def routing_job(home: Path, job_id: str) -> dict:
    # Deliberately bypass load_jobs(): it can repair/rewrite the live store.
    data = json.loads((home / "cron" / "jobs.json").read_bytes())
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise ValueError("noncanonical job store")
    matches = [job for job in jobs if isinstance(job, dict) and job.get("id") == job_id]
    if len(matches) != 1:
        raise ValueError("origin job is not unique")
    return {key: matches[0][key] for key in ROUTING_FIELDS if key in matches[0]}


def checked_route(home: Path, approval: Approval) -> tuple[dict, dict]:
    from cron.scheduler_delivery import _resolve_delivery_targets

    if home != current_home() or str(home) != approval.home:
        raise ValueError("profile mismatch")
    job = routing_job(home, approval.job_id)
    targets = _resolve_delivery_targets(job, for_failure=approval.lane == "failure")
    if len(targets) != 1 or target_key(targets[0]) != approval.target:
        raise ValueError("origin route differs from authorized single operator destination")
    # No topic creation, continuation, fallback lane, broadcast or customer destination.
    # The operator-DM identity is Leonard's private attestation, not inferred from an ID.
    if targets[0]["platform"] in ("local", "bot-chat") or targets[0].get("thread_id") is not None:
        raise ValueError("probe route unsupported")
    return job, targets[0]


def preflight(data: dict, *, now: float | None = None) -> dict:
    approval = Approval.parse(data)
    approval.check_window(time.time() if now is None else now)
    home = current_home()
    if str(home) != approval.home:
        raise ValueError("profile mismatch")
    job = routing_job(home, approval.job_id)
    # Plugin discovery in the operational resolver can initialize profile files.
    # A read-only preflight therefore inventories only; it NEVER certifies routing
    # or authorizes delivery. Submit and the live consumer both resolve the route.
    return {"probe_id": approval.probe_id, "origin_job_id": approval.job_id,
            "lane": approval.lane, "read_only": True, "routing_fields": sorted(job),
            "route_verified": False, "transport_verified": False,
            "delivery_authorized": False,
            "consumer_contract_required": "cron-alert-probe-v1"}


def submit(data: dict, *, now: float | None = None) -> dict:
    approval = Approval.parse(data)
    when = time.time() if now is None else now
    approval.check_window(when)
    home = current_home()
    route, _target = checked_route(home, approval)
    row = journal.reserve(home, data, route, when)
    # Commit intent before enqueue. Crashes/duplicate approvals cannot create a second send.
    journal.transition(home, row["execution_id"], "reserved", "queued")
    # Inert on older consumers: deliver=local means rollback can never turn this into
    # a generic scheduler send. Only our early delegate recognizes the private reference.
    job = {"id": row["execution_id"], "execution_id": row["execution_id"],
           "deliver": "local", "failure_deliver": "local", "_alert_probe": row["execution_id"]}
    delivery_queue.enqueue(row["execution_id"], job, "", for_failure=approval.lane == "failure")
    return journal.public(journal.get(home, approval.probe_id))


def acknowledge(data: dict) -> dict:
    expected = {"probe_id", "execution_id", "delivery_ref", "ack_ref", "received_by", "received_at"}
    if set(data) != expected or data["received_by"] != "ale":
        raise ValueError("invalid human receipt")
    handle(data["execution_id"], "probeexec")
    handle(data["delivery_ref"], "dlv")
    handle(data["ack_ref"], "ack")
    received_at = instant(data["received_at"])
    home = current_home()
    row = journal.get(home, data["probe_id"])
    if (row["execution_id"] != data["execution_id"] or row["delivery_ref"] != data["delivery_ref"]
            or row["state"] != "delivered" or not row["finished_at"] <= received_at <= time.time()):
        raise ValueError("human receipt does not identify this final delivery")
    if not journal.transition(home, row["execution_id"], "delivered", "confirmed",
                              ack_ref=data["ack_ref"], ack_at=received_at):
        raise ValueError("probe state changed")
    return journal.public(journal.get(home, row["probe_id"]))


def cancel(probe_id: str) -> dict:
    home = current_home()
    row = journal.get(home, probe_id)
    if row["state"] not in ("reserved", "queued") or not journal.transition(
            home, row["execution_id"], row["state"], "cancelled"):
        raise ValueError("cannot cancel an attempted probe; operator review required")
    return journal.public(journal.get(home, probe_id))
