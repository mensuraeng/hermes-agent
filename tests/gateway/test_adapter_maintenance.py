"""Lifecycle fences use synthetic owners only; no transport or gateway startup."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from gateway.adapter_maintenance import lifecycle_held
from gateway.config import Platform, PlatformConfig
from gateway.run_adapters import GatewayAdapterLifecycleMixin


@pytest.mark.parametrize('method', [
    '_handle_adapter_fatal_error_detached', '_handle_adapter_fatal_error_impl',
])
def test_fatal_recovery_does_not_touch_held_owner(method):
    owner = SimpleNamespace(lifecycle_held=True)
    # No runner attributes: any access beyond the gate fails this contraproof.
    asyncio.run(getattr(GatewayAdapterLifecycleMixin, method)(object(), owner))


def test_watcher_does_not_create_adapter_for_held_predecessor():
    predecessor = SimpleNamespace(lifecycle_held=True)
    runner = SimpleNamespace(_failed_platforms={Platform.TELEGRAM: {'predecessor': predecessor}})
    asyncio.run(GatewayAdapterLifecycleMixin._reconnect_failed_platform(runner, Platform.TELEGRAM, 0))
    assert runner._failed_platforms[Platform.TELEGRAM]['predecessor'] is predecessor


@pytest.mark.parametrize('hold_during', ['registry', 'creation'])
def test_watcher_rechecks_hold_after_slow_preparation(hold_during):
    predecessor = SimpleNamespace(lifecycle_held=False)
    info = {'predecessor': predecessor, 'next_retry': 0, 'attempts': 0,
            'config': PlatformConfig(enabled=True, token='SYNTHETIC')}
    candidate = SimpleNamespace(disconnect=AsyncMock())
    async def registry(*args):
        predecessor.lifecycle_held = hold_during == 'registry'
    async def create(*args):
        predecessor.lifecycle_held = True
        return candidate
    runner = SimpleNamespace(_failed_platforms={Platform.TELEGRAM: info},
        _flag_reconnect_needs_attention=MagicMock(),
        _run_in_executor_with_context=AsyncMock(side_effect=registry),
        _create_adapter_off_loop_deps=AsyncMock(side_effect=create),
        _connect_adapter_with_timeout=AsyncMock())
    with patch('gateway.run._dispose_unused_adapter', new_callable=AsyncMock) as dispose:
        asyncio.run(GatewayAdapterLifecycleMixin._reconnect_failed_platform(runner, Platform.TELEGRAM, 1))
    runner._connect_adapter_with_timeout.assert_not_awaited()
    if hold_during == 'registry':
        runner._create_adapter_off_loop_deps.assert_not_awaited()
        dispose.assert_not_awaited()
    else:
        dispose.assert_awaited_once_with(candidate)


def test_optional_hook_is_literal_and_fails_closed_on_error():
    assert not lifecycle_held(object())
    assert not lifecycle_held(MagicMock())
    class Broken:
        @property
        def lifecycle_held(self):
            raise RuntimeError('SYNTHETIC')
    assert lifecycle_held(Broken())
