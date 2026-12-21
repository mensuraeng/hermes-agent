#!/usr/bin/env bash
# Synthetic only; actual SDK with a fake terminal network, no real bot/token.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$SCRIPT_DIR/run_tests.sh" tests/cron/test_probe_telegram_once.py \
  -k real_sdk_fake_wire_final_receipt_and_human_ack -s -q
