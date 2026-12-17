#!/usr/bin/env -S bash -c 'exec "$BASH" "$(dirname "$0")/run-in-hermes-env" python3 "$0" "$@"'
"""Read-only admission-ledger check; see the Telegram guide for rollback prerequisites."""

import argparse
import json
from pathlib import Path
import sqlite3


def check_ledgers(databases: list[Path]) -> tuple[dict, int]:
    """Fail closed on unfinished work, steering, unknown schema or unknown statuses."""
    unsettled = {status: 0 for status in ("queued", "started", "unknown", "steering")}
    try:
        for database in databases:
            connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                connection.execute("PRAGMA query_only = ON")
                rows = connection.execute(
                    "SELECT status, outcome, COUNT(*) FROM session_admissions GROUP BY status, outcome"
                )
                for status, outcome, count in rows:
                    if status == "terminal":
                        if outcome == "steering":
                            unsettled["steering"] += count
                        elif outcome not in ("completed", "interrupted", "rejected", "failed", "cancelled", "steered"):
                            return {"verdict": "error", "reason": "unrecognized terminal outcome"}, 2
                    elif status in ("queued", "started", "unknown"):
                        unsettled[status] += count
                    else:
                        return {"verdict": "error", "reason": "unrecognized admission status"}, 2
            finally:
                connection.close()
    except (OSError, sqlite3.Error, ValueError):
        return {"verdict": "error", "reason": "cannot read every admission ledger"}, 2
    blocked = any(unsettled.values())
    return {"verdict": "blocked" if blocked else "ledger_clear", "unsettled": unsettled}, int(blocked)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("databases", type=Path, nargs="+", help="explicit state.db paths for ALL served profiles")
    args = parser.parse_args()
    result, code = check_ledgers(args.databases)
    print(json.dumps(result, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
