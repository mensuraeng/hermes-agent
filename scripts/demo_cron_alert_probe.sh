#!/usr/bin/env bash
# Synthetic only: the canonical runner scrubs credentials and isolates all homes.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$SCRIPT_DIR/run_tests.sh" tests/cron/test_alert_probe.py \
  -k e2e_same_route_delivery_receipt_ack_once_and_no_job_body -s -q
