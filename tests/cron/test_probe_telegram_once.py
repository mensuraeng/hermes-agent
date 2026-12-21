"""Real PTB/HTTPX plumbing, fake terminal network; no live token or endpoint."""
from __future__ import annotations
import ast
import asyncio
from pathlib import Path
import sqlite3
import time
from urllib.parse import parse_qs
from types import SimpleNamespace

import httpx
import pytest
from telegram import Bot, User
from telegram.request import HTTPXRequest

from cron.alert_probe import journal, service, telegram_once as once
from cron.alert_probe.delivery import CONTRACT
from plugins.platforms.telegram import telegram_network as network
from tests.cron.test_alert_probe import env, loop, consume, receipt


@pytest.fixture
def native(env, monkeypatch):
    monkeypatch.setattr(network, '_resolve_proxy_url', lambda **kw: None)
    calls = []
    outcome = {'kind': 'delivered'}
    async def terminal(pool, request):
        calls.append(request)
        if outcome['kind'] == 'timeout':
            raise httpx.ReadTimeout('synthetic uncertain')
        if outcome['kind'] == 'connect':
            raise httpx.ConnectError('synthetic refused')
        if outcome['kind'] == 'rate':
            return httpx.Response(429, json={'ok': False, 'error_code': 429,
                'description': 'synthetic flood', 'parameters': {'retry_after': 1}})
        if outcome['kind'] == 'redirect':
            return httpx.Response(307, headers={'location': 'https://invalid.invalid/never'})
        return httpx.Response(200, json={'ok': True, 'result': {'message_id': 731,
            'date': int(time.time()), 'chat': {'id': int(parse_qs((await request.aread()).decode()).get('chat_id', ['101'])[0]), 'type': 'private'}, 'text': 'TESTE'}})
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', terminal)
    transport = network.TelegramFallbackTransport(['149.154.166.110', '149.154.167.220'])
    request = HTTPXRequest(httpx_kwargs={'transport': transport, 'trust_env': False})
    bot = Bot('123456:synthetic-not-a-credential', request=request)
    object.__setattr__(bot, '_bot_user', User(123456, 'synthetic', True))
    class Native:
        cron_alert_probe_contracts = {'telegram': CONTRACT}
        _bot = bot
    # Exercise the actual native send entry without importing unrelated plugin startup.
    tree = ast.parse((Path(__file__).resolve().parents[2] / 'plugins/platforms/telegram/adapter.py').read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'TelegramAdapter')
    entry = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'send')
    module = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), entry], type_ignores=[])
    namespace = {}
    exec(compile(ast.fix_missing_locations(module), '<native-send-entry>', 'exec'), namespace)
    Native.send = namespace['send']
    adapter = Native()
    env.adapters[next(iter(env.adapters))] = adapter
    return SimpleNamespace(bot=bot, adapter=adapter, transport=transport, calls=calls,
                           outcome=outcome, request=request)


@pytest.mark.parametrize('lane', ['normal', 'failure'])
def test_real_sdk_fake_wire_final_receipt_and_human_ack(env, loop, native, lane):
    env.approval['lane'] = lane
    env.approval['target']['chat_id'] = '202' if lane == 'failure' else '101'
    untouched = env.store.read_bytes()
    queued = service.submit(env.approval)
    assert consume(env, loop) == 1
    row = journal.get(env.home, queued['probe_id'])
    assert row['state'] == 'delivered', row['state']
    assert row['message_id'] == '731'
    assert row['delivery_ref'].startswith('dlv_') and row['ack_ref'] is None
    assert not journal.public(row)['accepted']
    with journal.connect(env.home, readonly=True) as db:
        wire = dict(db.execute('SELECT * FROM probe_transport').fetchone())
    for field in ('probe_id', 'execution_id', 'origin_job_id', 'created_at', 'delivery_ref'):
        assert wire[field] == row[field]
    assert wire['state'] == 'delivered' and wire['delivered_at'] == row['finished_at']
    assert service.acknowledge(receipt(row))['accepted']
    assert consume(env, loop) == 0
    assert len(native.calls) == 1
    assert native.calls[0].url.host == 'api.telegram.org'  # no IP rewrite or fallback
    assert native.transport._fallbacks == {}
    assert env.store.read_bytes() == untouched
    print(f'SYNTHETIC {lane}: queue -> native SDK -> one fake wire -> persisted receipt -> identified human ACK')


@pytest.mark.parametrize('kind', ['timeout', 'connect', 'rate', 'redirect'])
def test_uncertain_or_rejected_never_retry_fallback_or_split(env, loop, native, kind):
    native.outcome['kind'] = kind
    queued = service.submit(env.approval)
    consume(env, loop)
    row = journal.get(env.home, queued['probe_id'])
    assert row['state'] == 'review' and row['delivery_ref'] is None
    assert len(native.calls) == 1 and not native.transport._fallbacks
    assert consume(env, loop) == 0
    with journal.connect(env.home, readonly=True) as db:
        assert db.execute('SELECT state FROM probe_transport').fetchone()[0] == 'review'


def envelope(env):
    row = journal.reserve(env.home, env.approval, env.job, time.time())
    assert journal.transition(env.home, row['execution_id'], 'reserved', 'attempting')
    meta = {'job_id': row['origin_job_id'], 'cron_probe_id': row['probe_id'],
            'execution_id': row['execution_id'], 'cron_probe_created_at': row['created_at'],
            'cron_probe_attempts': 1}
    from cron.alert_probe.model import payload
    text = payload(row['probe_id'], row['origin_job_id'], row['execution_id'], row['created_at'])
    return row, text, meta


def test_duplicate_and_crash_reservations_fence_a_second_native_call(env, native):
    row, text, meta = envelope(env)
    once.reserve_transport(env.home, row)  # simulated crash immediately before wire
    result = asyncio.run(once.send_probe(native.adapter, '101', text, None, meta))
    assert not result.success and not result.retryable and native.calls == []


@pytest.mark.parametrize('field,value', [('cron_probe_id', 'probe_'+'9'*32),
    ('execution_id', 'probeexec_'+'9'*32), ('job_id', '0'*12),
    ('cron_probe_created_at', 1), ('cron_probe_attempts', 2), ('thread_id', '1')])
def test_invalid_correlations_fail_before_wire(env, native, field, value):
    _, text, meta = envelope(env)
    meta[field] = value
    result = asyncio.run(once.send_probe(native.adapter, '101', text, None, meta))
    assert not result.success and native.calls == []


@pytest.mark.parametrize('policy', ['redirects', 'hooks', 'custom_transport', 'pool_retry', 'old_network'])
def test_unaudited_pipeline_refused(env, native, monkeypatch, policy):
    _, text, meta = envelope(env)
    if policy == 'redirects':
        native.request._client.follow_redirects = True
    elif policy == 'hooks':
        native.request._client.event_hooks['request'] = [lambda r: None]
    elif policy == 'custom_transport':
        native.request._client._transport = httpx.MockTransport(lambda r: httpx.Response(200))
    elif policy == 'old_network':
        monkeypatch.setattr(type(native.transport), 'cron_alert_probe_network_contract', None)
    else:
        primary = native.transport._primary
        inner = getattr(primary, '_inner', primary)
        inner._pool._retries = 1
    result = asyncio.run(once.send_probe(native.adapter, '101', text, None, meta))
    assert not result.success and native.calls == []


def test_context_local_strict_hook_leaves_normal_delivery_unchanged(native):
    async def scenario():
        request = httpx.Request('POST', 'https://api.telegram.org/synthetic')
        await native.transport.handle_async_request(request)
        assert native.calls[0].url.host != 'api.telegram.org'  # ordinary path still IP walk
        native.calls.clear()
        attempt = once.Attempt()
        token = once._attempt.set(attempt)
        try:
            await native.transport.handle_async_request(request)
            with pytest.raises(ValueError):
                await native.transport.handle_async_request(request)
            assert attempt.calls == 1
        finally:
            once._attempt.reset(token)
        assert once.active_attempt() is None
    asyncio.run(scenario())
