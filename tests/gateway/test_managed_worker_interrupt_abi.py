"""Shutdown interrupts an adopted ManagedWorker through request_hard_interrupt; a TypeError there
aborted GatewayRunner.stop() and left the process alive until launchd killed it."""
from unittest.mock import MagicMock

from agent.interrupt_compat import request_hard_interrupt
from gateway.session_managed_worker import ManagedWorker


def test_hard_interrupt_stops_worker_and_survives_a_lost_one():
    worker = ManagedWorker(MagicMock())
    assert request_hard_interrupt(worker, "Profile stopping", tool_reason="gateway shutdown")
    assert worker.stop.is_set()
    worker.closed.set()
    assert request_hard_interrupt(worker, "Profile stopping", tool_reason="gateway shutdown")
