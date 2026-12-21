"""Private operator mailbox tests: only local synthetic files and callbacks."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from plugins.platforms.whatsapp.bridge_maintenance import MaintenanceDenied
from plugins.platforms.whatsapp.bridge_maintenance_control import Command, Mailbox, prepare_control, stop_control

HOLD = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@pytest.fixture
def box(tmp_path):
    tmp_path.chmod(0o700)
    return Mailbox(str(tmp_path.resolve()))


@pytest.fixture
def control():
    return SimpleNamespace(held=False, phase="running", request=AsyncMock())


def write(box, value):
    target = box.directory / "request.json"
    target.write_text(json.dumps(value))
    target.chmod(0o600)


def command(box, sequence=1, **changes):
    value = dict(op="hold", epoch=box.epoch, sequence=sequence, hold_id=HOLD,
                 expires_at=(datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat())
    value.update(changes)
    return value


def receipt(box):
    return json.loads((box.directory / "status.json").read_text())


def test_only_exact_lifecycle_requests_are_dispatched_once(box, control):
    write(box, command(box))
    asyncio.run(box.step(control))
    control.request.assert_awaited_once_with("hold", HOLD, expected_hash=None)
    assert receipt(box)["sequence"] == 1 and receipt(box)["ok"]
    asyncio.run(box.step(control))
    control.request.assert_awaited_once()
    assert (box.directory / "status.json").stat().st_mode & 0o077 == 0
    assert set(receipt(box)) == {"epoch", "sequence", "ok", "pending", "held", "phase", "observed_at"}


@pytest.mark.parametrize("changes", [{"op": "send"}, {"endpoint": "PLACEHOLDER"},
    {"epoch": "INVALID"}, {"hold_id": "INVALID"}, {"sequence": True},
    {"expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()},
    {"expires_at": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()},
    {"body": "SYNTHETIC_ONLY"}, {"expected_hash": "a" * 16}, {"op": ["hold"]}])
def test_invalid_commands_do_not_reach_owner(box, control, changes):
    write(box, command(box, **changes))
    asyncio.run(box.step(control))
    control.request.assert_not_called()
    assert receipt(box)["error"] == "bridge_maintenance_denied"
    assert "SYNTHETIC_ONLY" not in json.dumps(receipt(box))


def test_old_epoch_or_out_of_order_sequence_cannot_replay(box, control):
    for value in [command(box, sequence=2), command(box, epoch=HOLD)]:
        write(box, value)
        asyncio.run(box.step(control))
    control.request.assert_not_called()
    write(box, command(box))
    asyncio.run(box.step(control))
    restarted = Mailbox(str(box.directory))
    asyncio.run(restarted.step(control))
    control.request.assert_awaited_once()
    assert restarted.epoch != box.epoch


def test_denial_is_retained_when_request_is_repeated(box, control):
    control.request.side_effect = RuntimeError("SYNTHETIC_PRIVATE_ERROR")
    write(box, command(box))
    asyncio.run(box.step(control))
    asyncio.run(box.step(control))
    control.request.assert_awaited_once()
    value = receipt(box)
    assert value["ok"] is False and value["sequence"] == 1
    assert "SYNTHETIC_PRIVATE_ERROR" not in json.dumps(value)


def test_symlink_public_and_oversize_requests_denied(box, control):
    target = box.directory / "request.json"
    outside = box.directory / "SYNTHETIC_OTHER"
    outside.write_text(json.dumps(command(box)))
    target.symlink_to(outside)
    asyncio.run(box.step(control))
    control.request.assert_not_called()
    assert receipt(box)["ok"] is False


def test_public_request_denied(box, control):
    write(box, command(box))
    (box.directory / "request.json").chmod(0o644)
    asyncio.run(box.step(control))
    control.request.assert_not_called()


def test_oversize_request_denied(box, control):
    write(box, {"op": "X" * 4097})
    asyncio.run(box.step(control))
    control.request.assert_not_called()


def test_private_control_directory_and_explicit_opt_in_required(tmp_path):
    assert prepare_control({}) is None
    for value in [{"bridge_maintenance_directory": str(tmp_path)},
                  {"bridge_maintenance_enabled": True},
                  {"bridge_maintenance_enabled": True, "owner_policy": "relative"}]:
        with pytest.raises(MaintenanceDenied): prepare_control(value)
    tmp_path.chmod(0o755)
    with pytest.raises(MaintenanceDenied): Mailbox(str(tmp_path.resolve()))


def test_respawn_schema_requires_hash(box):
    with pytest.raises(MaintenanceDenied): Command.parse(command(box, op="respawn"))
    parsed = Command.parse(command(box, op="respawn", expected_hash="a" * 16))
    assert parsed.expected_hash == "a" * 16


def test_service_cancellation_does_not_release_hold(box, control):
    async def scenario():
        event = asyncio.Event()
        async def wait(control):
            event.set()
            await asyncio.Event().wait()
        box.step = wait
        box.start(control)
        await event.wait()
        await stop_control(SimpleNamespace(_maintenance_mailbox=box))
        assert box.task.cancelled()
    control.held, control.phase = True, "stopped"
    asyncio.run(scenario())
    control.request.assert_not_called()
    assert control.held


def test_expiry_rechecked_after_receipt_write(box, control):
    write(box, command(box))
    # Expire only the second check, representing time spent in receipt I/O.
    with patch.object(Command, "check_expiry", side_effect=[None, MaintenanceDenied()]):
        asyncio.run(box.step(control))
    control.request.assert_not_called()
    assert receipt(box)["ok"] is False
