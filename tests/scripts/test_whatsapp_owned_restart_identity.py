"""The operator restart command fails closed when the reviewed identity changes."""
import importlib.util
import signal
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def command():
    spec = importlib.util.spec_from_file_location("owned_bridge_restart", Path.cwd() / "scripts/whatsapp-bridge/owned_bridge_restart.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def identities(command):
    identity = command.BridgeIdentity(12, 100.5, 10, 90.5, "/fixture/node", "/fixture/bridge_labels.mjs")
    child = MagicMock()
    child.create_time.return_value = identity.started
    child.ppid.return_value = identity.parent_pid
    child.exe.return_value = identity.executable
    child.cmdline.return_value = [identity.executable, identity.script]
    child.net_connections.return_value = [SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=3000))]
    parent = MagicMock()
    parent.create_time.return_value = identity.parent_started
    return identity, child, parent


@pytest.mark.parametrize("field", ["started", "parent_started", "parent_pid", "executable", "script", "port"])
def test_changed_identity_never_receives_signal(command, identities, field):
    identity, child, parent = identities
    changed = dict(identity.__dict__)
    changed[field] = "different" if isinstance(changed[field], str) else changed[field] + 1
    with pytest.raises(RuntimeError, match="identity changed"):
        command.restart(command.BridgeIdentity(**changed), lambda pid: child if pid == identity.pid else parent)
    child.send_signal.assert_not_called()
    parent.send_signal.assert_not_called()


def test_identity_is_checked_again_immediately_before_signal(command, identities):
    identity, child, parent = identities
    child.create_time.side_effect = [identity.started, identity.started + 1]
    with pytest.raises(RuntimeError, match="identity changed"):
        command.restart(identity, lambda pid: child if pid == identity.pid else parent)
    child.send_signal.assert_not_called()


def test_only_verified_child_is_signalled(command, identities):
    identity, child, parent = identities
    command.restart(identity, lambda pid: child if pid == identity.pid else parent)
    assert child.create_time.call_count == 2
    child.send_signal.assert_called_once_with(signal.SIGTERM)
    parent.send_signal.assert_not_called()
