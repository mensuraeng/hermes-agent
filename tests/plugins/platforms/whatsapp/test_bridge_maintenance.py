"""Synthetic owner lifecycle: no listener, child process, session or secret files."""

import asyncio
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from plugins.platforms.whatsapp.adapter import WhatsAppAdapter
from plugins.platforms.whatsapp.bridge_maintenance import (
    Launch, MaintenanceDenied, OwnerMaintenance, bridge_argv, is_held,
)

HOLD = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
INSTANCE = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
SOURCE = "a" * 16


@pytest.fixture
def harness():
    owner = WhatsAppAdapter.__new__(WhatsAppAdapter)
    owner._running, owner._shutting_down = True, False
    owner._fatal_error_code = owner._fatal_error_message = None
    owner.platform = "synthetic"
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
    launch = Launch.snapshot(["NODE", "BRIDGE", "--owner-policy", "/POLICY"], {"SCOPE": "ORIGINAL"}, 0o077)
    control = OwnerMaintenance(owner, launch, MagicMock(return_value=new), MagicMock(),
                               MagicMock(return_value=SOURCE), MagicMock(return_value=[]), AsyncMock())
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
    h.control.authenticate.return_value = (True, dict(status="connected", session=str(h.owner._session_path), scriptHash=SOURCE))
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


def test_launch_owns_immutable_snapshot():
    env, argv = {"SCOPE": "ORIGINAL"}, ["NODE", "--owner-policy", "/POLICY"]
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
    assert args[0][-2:] == ["--owner-policy", "/POLICY"]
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
