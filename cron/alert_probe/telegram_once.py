"""Candidate native Telegram probe lane. Never use as a generic send API.

Uses the already-resolved adapter's existing Bot, HTTPXRequest and primary pool.
Context-local network fencing leaves concurrent ordinary sends unchanged. There is
no IP walk, rich formatting, split, SDK rate limiter, reconnect or alternate bot.
"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
import json
import time
import uuid

from cron.alert_probe import journal
from cron.alert_probe.model import Approval, payload
from cron.alert_probe.service import current_home


@dataclass
class Attempt:
    calls: int = 0


_attempt: ContextVar[Attempt | None] = ContextVar("cron_probe_wire_attempt", default=None)


def active_attempt():
    return _attempt.get()


async def strict_request(transport, request):
    """One primary request; never touch fallback/sticky state or retry a failure."""
    import httpx

    attempt = active_attempt()
    if attempt is None or attempt.calls or request.method != "POST":
        raise ValueError("invalid probe wire attempt")
    # Installed f00d0df uses generation pools; the PR base uses direct pools.
    primary = await transport._get_primary() if hasattr(transport, "_get_primary") else transport._primary
    inner = primary
    if type(primary).__module__ == "plugins.platforms.telegram.telegram_pool" and type(primary).__name__ == "PoolGeneration":
        inner = primary._inner
    if type(inner) is not httpx.AsyncHTTPTransport or getattr(inner._pool, "_retries", None) != 0:
        raise ValueError("unaudited primary pool")
    attempt.calls += 1  # Fence before invoking the pool, including ambiguous failures.
    return await primary.handle_async_request(request)


def audited_bot(adapter):
    """Fail closed on custom SDK/request/rate-limit/redirect pipelines."""
    import httpx
    from telegram import Bot
    from telegram.ext import ExtBot
    from telegram.request import HTTPXRequest
    from plugins.platforms.telegram.telegram_network import TelegramFallbackTransport

    bot = adapter._bot
    if type(bot) not in (Bot, ExtBot) or getattr(bot, "rate_limiter", None) is not None:
        raise ValueError("unaudited bot")
    request = bot.request
    if type(request) is not HTTPXRequest or type(request._client) is not httpx.AsyncClient:
        raise ValueError("unaudited request")
    client = request._client
    if client.follow_redirects or client.auth is not None or any(client.event_hooks.values()):
        raise ValueError("unaudited client policy")
    # Only introspection; never log the URL (it contains the existing bot token).
    transport = client._transport_for_url(httpx.URL(bot.base_url))
    if (type(transport) is not TelegramFallbackTransport
            or getattr(type(transport), "cron_alert_probe_network_contract", None) != 1):
        raise ValueError("missing strict network hook")
    if getattr(adapter, "_send_path_degraded", False):
        raise ValueError("degraded native adapter")
    return bot


def reserve_transport(home, row):
    with journal.connect(home) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS probe_transport (
            execution_id TEXT PRIMARY KEY, probe_id TEXT UNIQUE NOT NULL,
            origin_job_id TEXT NOT NULL, created_at REAL NOT NULL,
            state TEXT NOT NULL, delivery_ref TEXT UNIQUE, delivered_at REAL, message_id TEXT)""")
        # Never reuse even if a process crashed before reaching the network.
        db.execute("INSERT INTO probe_transport VALUES(?,?,?,?,'attempting',NULL,NULL,NULL)",
                   (row['execution_id'], row['probe_id'], row['origin_job_id'], row['created_at']))


def finish_transport(home, row, state, ref=None, at=None, message_id=None):
    with journal.connect(home) as db:
        changed = db.execute("""UPDATE probe_transport SET state=?,delivery_ref=?,delivered_at=?,message_id=?
            WHERE execution_id=? AND probe_id=? AND state='attempting'""",
            (state, ref, at, message_id, row['execution_id'], row['probe_id'])).rowcount
        if changed != 1:
            raise ValueError("transport reservation changed")


async def send_probe(adapter, chat_id, content, reply_to, metadata):
    """Return only a persisted final receipt; a native message is not a human ACK."""
    from gateway.platforms.base import SendResult

    row = None
    claimed = False
    try:
        home = current_home()
        row = journal.by_execution(home, metadata.get('execution_id'))
        approval = Approval.parse(json.loads(row['approval_json']))
        approval.check_window(time.time())
        target = approval.target
        if (row['state'] != 'attempting' or metadata.get('cron_probe_id') != row['probe_id']
                or metadata.get('cron_probe_created_at') != row['created_at']
                or metadata.get('cron_probe_attempts') != 1
                or metadata.get('job_id') != row['origin_job_id']
                or target['platform'] != 'telegram' or chat_id != target['chat_id']
                or reply_to is not None or metadata.get('thread_id') is not None
                or content != payload(row['probe_id'], row['origin_job_id'], row['execution_id'], row['created_at'])):
            raise ValueError('invalid native probe envelope')
        bot = audited_bot(adapter)
        reserve_transport(home, row)
        claimed = True
        approval.check_window(time.time())
        attempt = Attempt()
        token = _attempt.set(attempt)
        try:
            # Plain text, one SDK call. No normal adapter retry/split/reconnect path.
            message = await bot.send_message(chat_id=chat_id, text=content, parse_mode=None,
                                             disable_web_page_preview=True)
        finally:
            _attempt.reset(token)
        # Reject SDK success if the audited network hook was not traversed exactly once.
        if (attempt.calls != 1 or message is None
                or str(getattr(getattr(message, 'chat', None), 'id', '')) != chat_id):
            raise ValueError('missing final network result')
        native = getattr(message, 'message_id', None)
        if native is not None and (type(native) is not int or native <= 0):
            raise ValueError('invalid native receipt')
        finished = time.time()
        ref = 'dlv_' + uuid.uuid4().hex
        finish_transport(home, row, 'delivered', ref, finished, str(native) if native is not None else None)
        return SendResult(success=True, message_id=str(native) if native is not None else None,
                          raw_response={'delivery_status': 'delivered', 'delivery_ref': ref,
                                        'probe_id': row['probe_id'], 'execution_id': row['execution_id'],
                                        'origin_job_id': row['origin_job_id'], 'created_at': row['created_at'],
                                        'delivered_at': finished})
    except Exception:
        if claimed:
            try:
                finish_transport(home, row, 'review')
            except Exception:
                pass  # attempting remains durable; never resend on uncertainty.
        return SendResult(success=False, error='probe blocked or uncertain; never retry', retryable=False)
