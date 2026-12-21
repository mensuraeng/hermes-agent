"""Operator-only CLI; no arbitrary payload or transport import option."""
from __future__ import annotations

import json
import os
import stat

from cron.alert_probe import journal, service


def private_json(filename: str) -> dict:
    # Refuse symlinks and files readable by another account. Never echo contents.
    fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > 16384):
            raise ValueError("private receipt file required")
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError("invalid receipt document")
    return value


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser("probe-alert", help="Gated one-attempt delivery-only TESTE")
    actions = parser.add_subparsers(dest="probe_action", required=True)
    for verb in ("preflight", "submit"):
        actions.add_parser(verb).add_argument("--approval-file", required=True)
    actions.add_parser("ack").add_argument("--receipt-file", required=True)
    for verb in ("status", "cancel"):
        actions.add_parser(verb).add_argument("probe_id")


def command(args) -> int:
    try:
        if args.probe_action == "preflight":
            result = service.preflight(private_json(args.approval_file))
        elif args.probe_action == "submit":
            result = service.submit(private_json(args.approval_file))
        elif args.probe_action == "ack":
            result = service.acknowledge(private_json(args.receipt_file))
        elif args.probe_action == "cancel":
            result = service.cancel(args.probe_id)
        else:
            result = journal.public(journal.get(service.current_home(), args.probe_id))
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception:
        # No payload, destination, path, platform errors or credentials on stdout/stderr.
        print('{"accepted":false,"operator_review_required":true}')
        return 2
