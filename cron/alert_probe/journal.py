"""Profile-local durable probe ledger, separate from recurring executions."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
from typing import Iterator
import uuid

from cron.alert_probe.model import Approval, handle, instant


STATES = {"reserved", "queued", "attempting", "delivered", "confirmed", "review", "cancelled"}


def path(home: Path) -> Path:
    return home / "cron" / "alert-probes.sqlite"


def validate(row: dict) -> dict:
    handle(row["probe_id"], "probe")
    handle(row["execution_id"], "probeexec")
    handle(row["approval_ref"], "apr")
    approval = Approval.parse(json.loads(row["approval_json"]))
    if (row["state"] not in STATES or row["probe_id"] != approval.probe_id
            or row["approval_ref"] != approval.approval_ref or row["origin_job_id"] != approval.job_id
            or row["lane"] != approval.lane):
        raise ValueError("invalid probe journal")
    created = instant(row["created_at"])
    for field, prefix in (("delivery_ref", "dlv"), ("ack_ref", "ack")):
        if row[field] is not None or row["state"] == "confirmed" or (
                field == "delivery_ref" and row["state"] == "delivered"):
            handle(row[field], prefix)
    if row["state"] in ("delivered", "confirmed"):
        finished = instant(row["finished_at"])
        if finished < created:
            raise ValueError("delivery precedes reservation")
    if row["state"] == "confirmed":
        if instant(row["ack_at"]) < finished:
            raise ValueError("acknowledgment precedes delivery")
    if ((row["ack_ref"] is not None and row["state"] != "confirmed")
            or (row["delivery_ref"] is not None and row["state"] not in ("delivered", "confirmed"))):
        raise ValueError("inconsistent probe references")
    return row


@contextmanager
def connect(home: Path, *, readonly: bool = False) -> Iterator[sqlite3.Connection]:
    database = path(home)
    if not readonly:
        database.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(database, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if database.is_symlink() or database.stat().st_mode & 0o077:
                raise ValueError("private probe journal required")
        else:
            os.close(fd)
    uri = database.resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rwc")
    db = sqlite3.connect(uri, uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        if readonly:
            db.execute("PRAGMA query_only=ON")
        else:
            database.chmod(0o600)
            db.execute("PRAGMA synchronous=FULL")
            db.execute("""CREATE TABLE IF NOT EXISTS probes (
                probe_id TEXT PRIMARY KEY, execution_id TEXT UNIQUE NOT NULL,
                approval_ref TEXT UNIQUE NOT NULL, origin_job_id TEXT NOT NULL, lane TEXT NOT NULL,
                state TEXT NOT NULL, created_at REAL NOT NULL, finished_at REAL, ack_at REAL,
                delivery_ref TEXT UNIQUE, ack_ref TEXT UNIQUE, message_id TEXT,
                approval_json TEXT NOT NULL, route_json TEXT NOT NULL)""")
        with db:
            yield db
    finally:
        db.close()


def get(home: Path, probe_id: str) -> dict:
    handle(probe_id, "probe")
    with connect(home, readonly=True) as db:
        row = db.execute("SELECT * FROM probes WHERE probe_id=?", (probe_id,)).fetchone()
    if row is None:
        raise ValueError("probe not found")
    return validate(dict(row))


def by_execution(home: Path, execution_id: str) -> dict:
    handle(execution_id, "probeexec")
    with connect(home, readonly=True) as db:
        row = db.execute("SELECT * FROM probes WHERE execution_id=?", (execution_id,)).fetchone()
    if row is None:
        raise ValueError("probe not found")
    return validate(dict(row))


def reserve(home: Path, approval_data: dict, route: dict, now: float) -> dict:
    approval = Approval.parse(approval_data)
    approval.check_window(now)
    execution_id = "probeexec_" + uuid.uuid4().hex
    with connect(home) as db:
        db.execute("BEGIN IMMEDIATE")
        # Reservation is committed before enqueue; a crash in that gap requires review.
        db.execute("INSERT INTO probes VALUES(?,?,?,?,?,'reserved',?,NULL,NULL,NULL,NULL,NULL,?,?)",
                   (approval.probe_id, execution_id, approval.approval_ref, approval.job_id,
                    approval.lane, now, json.dumps(approval_data, sort_keys=True),
                    json.dumps(route, sort_keys=True)))
    return get(home, approval.probe_id)


def transition(home: Path, execution_id: str, before: str, after: str, **fields) -> bool:
    if set(fields) - {"finished_at", "ack_at", "delivery_ref", "ack_ref", "message_id"}:
        raise ValueError("invalid journal update")
    with connect(home) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM probes WHERE execution_id=?", (execution_id,)).fetchone()
        if row is None:
            raise ValueError("probe not found")
        old = validate(dict(row))
        if old["state"] != before:
            return False
        validate({**old, "state": after, **fields})
        assignments = ",".join(["state=?", *(f"{name}=?" for name in fields)])
        db.execute(f"UPDATE probes SET {assignments} WHERE execution_id=? AND state=?",
                   (after, *fields.values(), execution_id, before))
    return True


def public(row: dict) -> dict:
    validate(row)
    # Native target/message_id and approval material stay private, even on errors.
    return {"accepted": row["state"] == "confirmed", **{
        key: row[key] for key in ("probe_id", "execution_id", "origin_job_id", "lane", "state",
                                 "created_at", "finished_at", "ack_at", "delivery_ref", "ack_ref")}}
