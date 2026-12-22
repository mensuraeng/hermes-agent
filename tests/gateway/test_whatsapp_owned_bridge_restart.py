import os
import shutil
import socket
import signal
from pathlib import Path
from unittest.mock import AsyncMock

import aiohttp
import pytest

from gateway.config import GatewayConfig, Platform, PlatformConfig
from gateway.run import GatewayRunner
from plugins.platforms.whatsapp import adapter as wa
from tests.waiting import async_wait_until


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_mode", ["http", "sigterm"])
async def test_real_gateway_restarts_owned_dummy_child_without_stopping_parent(tmp_path, monkeypatch, exit_mode):
    monkeypatch.setenv('HERMES_HOME', str(tmp_path / 'hermes-test-profile'))
    if not shutil.which('node'):
        pytest.skip('Node.js is required for the owned bridge process proof')
    parent_pid = os.getpid()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    bridge = tmp_path / 'dummy.mjs'
    auth = (Path.cwd() / 'scripts/whatsapp-bridge/bridge_auth.js').as_uri()
    bridge.write_text(f'''
import http from 'node:http';
import {{bridgeAuthProof}} from {auth!r};
const arg=n=>process.argv[process.argv.indexOf('--'+n)+1];
const token=process.env.HERMES_WHATSAPP_BRIDGE_TOKEN;
http.createServer((req,res)=>{{
 res.setHeader('content-type','application/json');
 if(req.url==='/auth-proof')return res.end(JSON.stringify({{authProof:bridgeAuthProof(token,req.headers['x-hermes-bridge-challenge'])}}));
 if(req.headers.authorization!=='Bearer '+token){{res.statusCode=401;return res.end('{{}}')}}
 if(req.url==='/exit'){{res.end('{{}}');setTimeout(()=>process.exit(0),20);return}}
 res.end(JSON.stringify(req.url==='/health'?{{status:'connected',sessionPath:arg('session')}}:[]));
}}).listen(Number(arg('port')),'127.0.0.1');
''')
    session = tmp_path / 'session'
    session.mkdir()
    sentinel = session / 'creds.json'
    sentinel.write_text('synthetic-session-sentinel')
    platform_config = PlatformConfig(enabled=True, extra={
        'bridge_script': str(bridge), 'bridge_port': port, 'session_path': str(session),
    })
    runner = GatewayRunner(GatewayConfig(platforms={Platform.WHATSAPP: platform_config}, sessions_dir=tmp_path / 'sessions'))
    runner.stop = AsyncMock()
    # No account, package installation, port reaping, or external requests enter this proof.
    monkeypatch.setattr(wa.WhatsAppAdapter, '_preflight', lambda self: True)
    monkeypatch.setattr(wa.WhatsAppAdapter, '_ensure_bridge_deps', lambda *args: True)
    monkeypatch.setattr(wa, 'find_node_executable', lambda name: shutil.which('node'))
    monkeypatch.setattr(wa, '_kill_stale_bridge_by_pidfile', lambda *args: None)
    monkeypatch.setattr(wa, '_kill_port_process', lambda *args: None)
    monkeypatch.setattr(runner, '_create_adapter_off_loop_deps', AsyncMock(side_effect=lambda *args: wa.WhatsAppAdapter(platform_config)))
    runner._flag_reconnect_needs_attention = lambda *args: None
    runner._schedule_restart_notice_replay = lambda: None
    runner._schedule_resume_pending_sessions = lambda **kwargs: None
    runner._redeliver_failed_obligations_for_platform = AsyncMock()
    first = wa.WhatsAppAdapter(platform_config)
    runner._wire_adapter_handlers(first)
    runner.adapters[Platform.WHATSAPP] = first
    runner.delivery_router.adapters = runner.adapters
    replacement = None
    try:
        assert await first.connect()
        initial_pid = first._bridge_process.pid
        if exit_mode == "sigterm":
            first._bridge_process.send_signal(signal.SIGTERM)
        else:
            async with aiohttp.ClientSession() as client:
                async with client.get(f'http://127.0.0.1:{port}/exit', headers={'Authorization': f'Bearer {first._bridge_token}'}) as response:
                    assert response.status == 200
        # The real adapter polling task reports exit and the real runner queues reconnect.
        await async_wait_until(
            lambda: Platform.WHATSAPP in runner._failed_platforms and Platform.WHATSAPP not in runner.adapters,
            timeout=10, what='owned bridge exit queued for reconnect',
        )
        # One real watcher tick, without waiting its ten-second timer.
        await runner._reconnect_failed_platform(Platform.WHATSAPP, float('inf'))
        replacement = runner.adapters[Platform.WHATSAPP]
        assert replacement is not first
        assert replacement._bridge_process.pid != initial_pid
        assert replacement._bridge_process.poll() is None
        assert os.getpid() == parent_pid
        runner.stop.assert_not_awaited()
        assert sentinel.read_text() == 'synthetic-session-sentinel'
        assert replacement._session_path == first._session_path
    finally:
        if replacement:
            # Only this test's owned dummy is terminated during cleanup.
            await replacement.disconnect()
        if first._running or (first._bridge_process and first._bridge_process.poll() is None):
            await first.disconnect()
