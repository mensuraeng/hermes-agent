"""Raquel follows 2 MENSURA WhatsApp groups: routing, intake, send lock, Telegram mirror, delivery check.

Bridge and Telegram are mocked. The send lock (group_guard.py) starts ON: with the lock on, no send
to a group reaches the bridge (counted on ``_bridge_req``). Every inbound message and every reply
(sent or held) is copied to Telegram COMUNICAÇÃO topic 58; a send without delivery confirmation warns there.
"""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from gateway.config import Platform, PlatformConfig
from gateway.platforms.base import SendResult

GESTAO = "120363427987019524@g.us"
GALPAO = "120363413986092725@g.us"
OTHER_GROUP = "120363000000000000@g.us"
DM = "5511999990000@s.whatsapp.net"
SENDER = "5511988887777@s.whatsapp.net"
RASCUNHO = ("Bom dia, equipe.\nA armação da laje do bloco B foi liberada pela fiscalização.\n"
            "Fonte: pendência 12 da obra Galpão.\nAção: Marcos, confirme a equipe de concretagem aqui.")


class _Resp:
    def __init__(self, payload, status=200):
        self.status, self._payload = status, payload

    async def json(self):
        return self._payload

    async def text(self):
        return str(self._payload)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Telegram:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    async def send(self, chat_id, content, metadata=None, **kw):
        self.sent.append((chat_id, content, metadata))
        return SendResult(success=self.ok, message_id="900" if self.ok else None, error=None if self.ok else "boom")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("WHATSAPP_GROUP_SEND_CHATS", f"{GESTAO},{GALPAO}")
    monkeypatch.setenv("WHATSAPP_GROUP_MIRROR_TARGET", "-1004370349037:58")
    monkeypatch.setenv("WHATSAPP_GROUP_MIRROR_PROFILE", "raquel")
    return tmp_path


def _adapter(monkeypatch, tg=None):
    from plugins.platforms.whatsapp.adapter import WhatsAppAdapter

    adapter = WhatsAppAdapter(PlatformConfig(enabled=True, extra={}))
    calls = []

    def _bridge_req(method, path, timeout, **kw):
        calls.append((method, path, kw.get("json")))
        return _Resp({"messageId": "3EB0MID"})

    adapter._bridge_req = _bridge_req
    adapter._http_session = object()
    adapter._running = True
    adapter._bridge_calls = calls
    adapter._group_rhythm.first = (0.0, 0.0)  # rhythm has its own tests below; send tests don't wait 3-5 min
    tg = tg or _Telegram()
    monkeypatch.setattr(adapter, "_group_mirror_adapter", lambda: tg)
    return adapter, calls, tg


async def _drain():
    for _ in range(5):
        await asyncio.sleep(0)


def _unlock(home: Path):
    from plugins.platforms.whatsapp.group_guard import UNLOCK_SENTINEL
    (home / UNLOCK_SENTINEL).touch()


# ── send lock ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_lock_on_by_default_makes_zero_bridge_calls_for_any_group_send(env, monkeypatch):
    adapter, calls, tg = _adapter(monkeypatch)
    for chat in (GESTAO, GALPAO, OTHER_GROUP):
        r = await adapter.send(chat, "Bom dia, equipe.")
        assert not r.success and r.error.startswith("whatsapp_group_send_lock") and r.error_kind == "forbidden"
        assert adapter._send_retry_is_final(r)
    assert not (await adapter.edit_message(GESTAO, "3EB0X", "editado")).success
    assert not (await adapter._post_bridge_message("send-poll", {"chatId": GALPAO, "question": "?"}, timeout=5)).success
    assert not (await adapter._post_bridge_message("send-media", {"chatId": GALPAO, "caption": "foto"}, timeout=5)).success
    # the retry wrapper treats the refusal as final: still nothing reaches /send
    assert not (await adapter._send_with_retry(GESTAO, "de novo")).success
    await _drain()
    assert calls == []  # 0 calls to the bridge (/send, /edit, /send-poll, /send-media)
    held = [c for _, c, _ in tg.sent if "retida (trava)" in c]
    assert len(held) >= 5 and any("Bom dia, equipe." in c for c in held)
    assert all(chat == "-1004370349037" and meta == {"thread_id": "58"} for chat, _, meta in tg.sent)
    assert not any(OTHER_GROUP in c for _, c, _ in tg.sent)  # unlisted groups are refused, not mirrored


@pytest.mark.asyncio
async def test_lock_never_touches_dms(env, monkeypatch):
    adapter, calls, tg = _adapter(monkeypatch)
    assert (await adapter.send(DM, "oi")).success
    await _drain()
    assert [p for _, p, _ in calls] == ["send"] and tg.sent == []


@pytest.mark.asyncio
async def test_unlocked_group_reply_becomes_a_minuta_never_a_send(env, monkeypatch):
    """Alê 08/12: unlocked, the gateway still sends nothing to a group; the reply waits for Amy's verdict."""
    from plugins.platforms.whatsapp.group_minuta import Fila
    _unlock(env)
    adapter, calls, _ = _adapter(monkeypatch)
    for chat in (GESTAO, GALPAO):
        r = await adapter.send(chat, RASCUNHO)
        assert not r.success and "aguardando veredito da Amy" in r.error and adapter._send_retry_is_final(r)
    r = await adapter.send(OTHER_GROUP, RASCUNHO)
    assert not r.success and "fora da lista" in r.error
    await _drain()
    assert calls == []
    assert sorted(m["grupo"] for m in Fila(env).todas()) == sorted([GESTAO, GALPAO])


@pytest.mark.asyncio
async def test_inert_without_config(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    for k in ("WHATSAPP_GROUP_SEND_CHATS", "WHATSAPP_GROUP_MIRROR_TARGET", "WHATSAPP_GROUP_MIRROR_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    adapter, calls, tg = _adapter(monkeypatch)
    assert (await adapter.send(OTHER_GROUP, "x")).success
    await _drain()
    assert len(calls) == 1 and tg.sent == []


@pytest.mark.asyncio
async def test_standalone_send_is_locked_before_any_session(env, monkeypatch):
    import aiohttp

    from plugins.platforms.whatsapp import adapter as mod

    def _boom(*a, **k):
        raise AssertionError("no HTTP session may open while the lock is on")

    monkeypatch.setattr(aiohttp, "ClientSession", _boom)
    out = await mod._standalone_send(PlatformConfig(enabled=True, extra={}), GALPAO, "teste")
    assert "whatsapp_group_send_lock" in str(out)


# ── mirror + delivery check ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_inbound_is_mirrored_with_sender_and_sender_id_reaches_context(env, monkeypatch):
    monkeypatch.setenv("WHATSAPP_GROUP_POLICY", "allowlist")
    monkeypatch.setenv("WHATSAPP_GROUP_ALLOWED_USERS", f"{GESTAO},{GALPAO}")
    monkeypatch.setenv("WHATSAPP_FREE_RESPONSE_CHATS", f"{GESTAO},{GALPAO}")
    adapter, _, tg = _adapter(monkeypatch)
    data = {"chatId": GALPAO, "chatName": "Galpão Ida da Silva", "isGroup": True, "body": "Cadê o relatório?",
            "senderId": SENDER, "senderName": "Alê", "messageId": "IN1"}
    adapter._group_mirror_inbound(data)
    event = await adapter._build_message_event(dict(data))
    await _drain()
    assert event.source.user_id == SENDER  # the real sender is kept, never replaced by the owner
    (chat, text, meta), = tg.sent
    assert chat == "-1004370349037" and meta == {"thread_id": "58"}
    assert "Recebida" in text and SENDER in text and "Alê" in text and "Cadê o relatório?" in text


@pytest.mark.asyncio
async def test_delivery_status_confirms_the_send(env, monkeypatch):
    adapter, _, tg = _adapter(monkeypatch)
    adapter._group_confirm_timeout = 0.05
    adapter._group_track_sent(GESTAO, SendResult(success=True, message_id="3EB0MID"), "Bom dia")
    adapter._group_confirm_delivery({"event": "delivery_status", "messageId": "3EB0MID", "status": "server_ack"})
    await asyncio.sleep(0.1)
    assert not any("Conferência falhou" in c for _, c, _ in tg.sent)


@pytest.mark.asyncio
async def test_missing_confirmation_warns_in_topic(env, monkeypatch):
    adapter, _, tg = _adapter(monkeypatch)
    adapter._group_confirm_timeout = 0.05
    adapter._group_track_sent(GESTAO, SendResult(success=True, message_id="3EB0MID"), "Bom dia")
    await asyncio.sleep(0.1)
    await _drain()
    assert any("Conferência falhou" in c and "3EB0MID" in c for _, c, _ in tg.sent)


@pytest.mark.asyncio
async def test_error_status_and_empty_message_id_warn(env, monkeypatch):
    adapter, _calls, tg = _adapter(monkeypatch)
    adapter._group_track_sent(GESTAO, SendResult(success=True, message_id="3EB0MID"), "Bom dia")
    adapter._group_confirm_delivery({"messageId": "3EB0MID", "status": "error"})
    adapter._group_track_sent(GALPAO, SendResult(success=True, message_id=None), "Boa tarde, equipe")
    await _drain()
    warns = [c for _, c, _ in tg.sent if "Conferência falhou" in c]
    assert any("erro" in c for c in warns) and any("não devolveu messageId" in c for c in warns)


@pytest.mark.asyncio
async def test_mirror_failure_never_breaks_whatsapp(env, monkeypatch):
    _unlock(env)
    adapter, calls, _ = _adapter(monkeypatch, tg=_Telegram(ok=False))
    assert (await adapter.send(DM, "oi")).success and len(calls) == 1
    r = await adapter.send(GESTAO, RASCUNHO)  # the minuta is still created when topic 58 fails
    assert "aguardando veredito" in r.error
    monkeypatch.setattr(adapter, "_group_mirror_adapter", lambda: None)
    assert await adapter._group_mirror_send("x") is False


# ── routing + intake ─────────────────────────────────────────────────────────


def test_the_two_groups_route_to_raquel_and_nothing_else():
    from gateway.profile_routing import match_profile_route, parse_profile_routes

    routes = parse_profile_routes([
        {"name": "mensura-gestao-ativos", "platform": "whatsapp", "chat_id": GESTAO, "profile": "raquel"},
        {"name": "galpao-ida-da-silva", "platform": "whatsapp", "chat_id": GALPAO, "profile": "raquel"},
    ])
    for chat in (GESTAO, GALPAO):
        assert match_profile_route(routes, "whatsapp", chat_id=chat).profile == "raquel"
    assert match_profile_route(routes, "whatsapp", chat_id=OTHER_GROUP) is None
    assert match_profile_route(routes, "whatsapp", chat_id=DM) is None
    assert match_profile_route(routes, "telegram", chat_id=GESTAO) is None


def test_intake_allowlist_takes_only_the_two_groups_without_mention(monkeypatch):
    from plugins.platforms.whatsapp.adapter import WhatsAppAdapter

    monkeypatch.delenv("WHATSAPP_FREE_RESPONSE_CHATS", raising=False)
    adapter = object.__new__(WhatsAppAdapter)
    adapter.platform = Platform.WHATSAPP
    adapter.config = PlatformConfig(enabled=True, extra={"free_response_chats": [GESTAO, GALPAO]})
    adapter._message_handler = AsyncMock()
    adapter._dm_policy = "disabled"
    adapter._allow_from = set()
    adapter._group_policy = "allowlist"
    adapter._group_allow_from = {GESTAO, GALPAO}
    adapter._mention_patterns = adapter._compile_mention_patterns()
    adapter._free_response_chats = adapter._whatsapp_free_response_chats()

    def group(chat):
        return {"isGroup": True, "body": "bom dia", "chatId": chat, "senderId": SENDER,
                "mentionedIds": [], "botIds": ["15551230000@s.whatsapp.net"], "quotedParticipant": ""}

    assert adapter._should_process_message(group(GESTAO)) is True
    assert adapter._should_process_message(group(GALPAO)) is True
    assert adapter._should_process_message(group(OTHER_GROUP)) is False
    assert adapter._should_process_message({"isGroup": False, "body": "oi", "chatId": DM, "senderId": DM,
                                            "from": DM, "botIds": [], "mentionedIds": []}) is False


def test_readonly_audit_still_runs_before_every_filter():
    src = (Path(__file__).resolve().parents[2] / "scripts/whatsapp-bridge/bridge.js").read_text()
    assert "const intake = bindSocketCallbacks(intakeSocket);" in src
    upsert = src[src.index("intake.on('messages.upsert'"):]
    assert upsert.index("auditMessageForLeonard(") < upsert.index("if (type !== 'notify'")  # before every filter
    assert "readonly-messages.jsonl" in src


# ── rhythm (Alê 07/12): 3-5 min first reply, 1-min batching, end after 15 min idle ─────────────


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _rhythm(first=240.0, idle_end=900.0):
    from plugins.platforms.whatsapp.group_guard import GroupRhythm
    clock, drawn = _Clock(), []

    def rng(a, b):
        drawn.append((a, b))
        return first
    return GroupRhythm(idle_end=idle_end, clock=clock, rng=rng), clock, drawn


def test_rhythm_first_reply_waits_random_3_to_5_min_and_batches():
    r, clock, drawn = _rhythm(first=240.0)
    r.on_message(GESTAO)
    assert drawn == [(180.0, 300.0)] and r.delay(GESTAO) == 240.0
    clock.t += 100; r.on_message(GESTAO)  # more messages during the wait do not push it
    assert r.delay(GESTAO) == 140.0 and len(drawn) == 1


def test_rhythm_active_conversation_answers_on_next_minute_tick():
    r, clock, _ = _rhythm(first=200.0)
    r.on_message(GESTAO); clock.t += 200  # first reply due now
    assert r.delay(GESTAO) == 0.0
    clock.t += 15; r.on_message(GESTAO)
    assert r.delay(GESTAO) == 45.0  # next 1-min check
    clock.t += 45
    assert r.delay(GESTAO) == 0.0


def test_rhythm_conversation_ends_after_idle_and_next_waits_again():
    r, clock, drawn = _rhythm(first=180.0)
    r.on_message(GESTAO); clock.t += 180; r.touch(GESTAO)
    clock.t += 899; r.on_message(GESTAO)
    assert len(drawn) == 1  # still the same conversation
    clock.t += 900; r.on_message(GESTAO)
    assert len(drawn) == 2 and r.delay(GESTAO) == 180.0  # new conversation, new 3-5 min wait


def test_rhythm_is_per_group_and_proactive_send_waits():
    r, clock, _ = _rhythm(first=300.0)
    r.on_message(GESTAO); clock.t += 600
    assert r.send_wait(GESTAO) == 0.0  # GESTAO conversation is open
    assert r.send_wait(GALPAO) == 300.0  # GALPAO: a proactive send opens a conversation


def test_idle_end_is_configurable(env, monkeypatch):
    monkeypatch.setenv("WHATSAPP_GROUP_IDLE_END_SECONDS", "600")
    adapter, _, _ = _adapter(monkeypatch)
    assert adapter._group_rhythm.idle_end == 600.0


@pytest.mark.asyncio
async def test_adapter_batches_group_messages_on_rhythm(env, monkeypatch):
    from types import SimpleNamespace
    adapter, _, _ = _adapter(monkeypatch)
    r, _clock, _ = _rhythm(first=240.0)
    adapter._group_rhythm = r
    monkeypatch.setattr("gateway.platforms.base.BasePlatformAdapter._enqueue_text_event", lambda self, ev: None)
    ev = SimpleNamespace(source=SimpleNamespace(chat_id=GALPAO))
    adapter._enqueue_text_event(ev)
    assert adapter._text_batch_delay_for(ev) == 240.0
    dm = SimpleNamespace(source=SimpleNamespace(chat_id=DM), _last_chunk_len=0)
    adapter._enqueue_text_event(dm)
    assert adapter._text_batch_delay_for(dm) == adapter._text_batch_delay_seconds  # DMs keep the normal batching


@pytest.mark.asyncio
async def test_proactive_group_send_waits_nothing_in_the_gateway(env, monkeypatch):
    """The 3-5 min wait now lives in the minuta's deadline (Amy's window); the gateway never sleeps on it."""
    import plugins.platforms.whatsapp.adapter as mod
    from plugins.platforms.whatsapp.group_minuta import Fila
    _unlock(env)
    adapter, calls, _ = _adapter(monkeypatch)
    adapter._group_rhythm, _, _ = _rhythm(first=210.0)
    slept, real_sleep = [], asyncio.sleep

    async def fake_sleep(s):
        slept.append(s)
        await real_sleep(0)
    monkeypatch.setattr(mod.asyncio, "sleep", fake_sleep)
    r = await adapter.send(GESTAO, RASCUNHO)
    monkeypatch.setattr(mod.asyncio, "sleep", real_sleep)
    assert not r.success and calls == [] and slept == []
    (m,) = Fila(env).todas()
    assert 180.0 <= m["prazo"] - m["criado_em"] <= 300.0


# ── content: price/proposal/deadline/commitment waits for Alê's OK ─────────────────────────────


def test_sensitive_content_detection():
    from plugins.platforms.whatsapp.group_guard import sensitive
    for t in ("O preço fica R$ 10 mil", "PROPOSTA segue", "orçamento revisado", "o prazo é sexta",
              "me comprometo a entregar", "damos desconto", "Relatório anexado na pasta", "ok"):
        assert sensitive(t), t
    for t in ("Bom dia, equipe", "Recebido, obrigada."):
        assert not sensitive(t), t


@pytest.mark.asyncio
async def test_sensitive_reply_is_escalated_even_unlocked(env, monkeypatch):
    from plugins.platforms.whatsapp.group_minuta import Fila
    _unlock(env)
    adapter, calls, tg = _adapter(monkeypatch)
    r = await adapter.send(GALPAO, "A proposta é R$ 50 mil com prazo de 30 dias")
    assert not r.success and "escalada para Alê (preço)" in r.error and adapter._send_retry_is_final(r)
    assert (await adapter.send(DM, "o preço é X")).success  # DMs are outside this guard
    await _drain()
    assert [j["chatId"] for _, _, j in calls] == [DM] and Fila(env).todas() == []
    assert any("Escalada para Alê (preço)" in c for _, c, _ in tg.sent)


# ── revisão independente 1 (F1-F4, F8, F9): every gate at every entry point ─────────────────


@pytest.mark.asyncio
async def test_f1_relock_sends_nothing(env, monkeypatch):
    from plugins.platforms.whatsapp.group_guard import UNLOCK_SENTINEL
    _unlock(env)
    adapter, calls, tg = _adapter(monkeypatch)
    (env / UNLOCK_SENTINEL).unlink()  # Leonard re-arms the lock
    r = await adapter.send(GESTAO, RASCUNHO)
    await _drain()
    assert not r.success and "trava ligada" in r.error and calls == []
    assert any("retida (trava)" in c for _, c, _ in tg.sent)


@pytest.mark.asyncio
async def test_f2_standalone_never_posts_to_a_group_even_unlocked(env, monkeypatch):
    import aiohttp

    from plugins.platforms.whatsapp import adapter as mod
    _unlock(env)

    def _boom(*a, **k):
        raise AssertionError("standalone must not open a session for a group")
    monkeypatch.setattr(aiohttp, "ClientSession", _boom)
    session = env / "platforms" / "whatsapp" / "session"
    session.mkdir(parents=True)
    mod._load_or_create_bridge_token(session)  # a live bridge: only the group gate can stop the POST
    for chat in (GALPAO, GESTAO.upper(), GESTAO.replace("@g.us", "@lid")):
        out = await mod._standalone_send(PlatformConfig(enabled=True, extra={}), chat,
                                         "A proposta tem preço R$ 100 e prazo amanhã")
        assert "whatsapp_group_send_lock" in str(out) and "nothing was sent" in str(out), chat


def test_f3_reviewer_phrases_are_held():
    from plugins.platforms.whatsapp.group_guard import sensitive
    for t in ("Custa 10 mil reais", "Entregamos amanhã", "Garantimos conclusão em 10 dias",
              "fica pronto até dia 15", "o valor é cinquenta", "prometo resolver"):
        assert sensitive(t), t


def test_f4_rhythm_is_shared_across_processes_through_the_file(tmp_path):
    from plugins.platforms.whatsapp.group_guard import GroupRhythm
    clock, path = _Clock(), tmp_path / "whatsapp-group-rhythm.json"
    gateway = GroupRhythm(clock=clock, rng=lambda a, b: 240.0, path=path)
    sender = GroupRhythm(clock=clock, rng=lambda a, b: 999.0, path=path)  # another process
    gateway.on_message(GESTAO)  # a new conversation: first reply due in 240 s
    clock.t += 1
    assert sender.send_wait(GESTAO, tick=True) == 239.0  # never 0 for a message that just arrived
    clock.t += 250
    assert sender.send_wait(GESTAO, tick=True) == 49.0  # active: next 1-min tick
    assert oct(path.stat().st_mode & 0o777) == "0o600"


@pytest.mark.asyncio
async def test_f8_group_twins_and_raquel_turn_destinations_are_refused(env, monkeypatch):
    import hermes_scope
    _unlock(env)
    adapter, calls, _ = _adapter(monkeypatch)
    for chat in (GESTAO.replace("@g.us", "@lid"), GESTAO.upper(), OTHER_GROUP):
        r = await adapter.send(chat, "Bom dia")
        assert not r.success and "whatsapp_group_send_lock" in r.error, chat
    raquel = env / "profiles" / "raquel"
    raquel.mkdir(parents=True)
    (raquel / ".env").write_text("WHATSAPP_ENABLED=true\n")  # like production: the group keys live only in the root .env
    from agent import secret_scope
    mtok = secret_scope.set_multiplex_context(True)  # multiplexed: a scoped miss never falls back to os.environ
    tok = hermes_scope.push_state(home=str(raquel), secrets=hermes_scope.BoundSecrets({}, str(raquel)))
    try:  # inside Raquel's turn nothing leaves for a DM, a LID or another group
        for chat in (DM, "5511999990000@lid", OTHER_GROUP):
            r = await adapter.send(chat, "Bom dia")
            assert not r.success and "fora da lista" in r.error, chat
        r = await adapter.send(GESTAO, RASCUNHO)  # the listed groups still get a minuta
        assert "aguardando veredito" in r.error
    finally:
        hermes_scope.pop_state(tok)
        secret_scope.reset_multiplex_context(mtok)
    assert calls == []


@pytest.mark.asyncio
async def test_f9_error_after_server_ack_still_warns(env, monkeypatch):
    adapter, _, tg = _adapter(monkeypatch)
    adapter._group_confirm_timeout = 0.05
    adapter._group_track_sent(GESTAO, SendResult(success=True, message_id="3EB0MID"), "Bom dia")
    adapter._group_confirm_delivery({"messageId": "3EB0MID", "status": "server_ack"})
    adapter._group_confirm_delivery({"messageId": "3EB0MID", "status": "error"})
    await asyncio.sleep(0.1)
    await _drain()
    warns = [c for _, c, _ in tg.sent if "Conferência falhou" in c]
    assert len(warns) == 1 and "erro" in warns[0]  # the error, and no deadline warning after it
    assert adapter._group_pending_confirm == {} and adapter._group_acked == set()


# ── revisão independente 2 (F3, F4, F8): the reviewer's adversarial cases ──────────────────


@pytest.mark.asyncio
async def test_r2_f3_paraphrases_need_ale_ok_and_only_courtesy_passes(env, monkeypatch):
    from plugins.platforms.whatsapp.group_guard import sensitive
    for t in ("O serviço sai por quinhentos", "Estará pronto dentro de dois dias",
              "Pode contar conosco, faremos tudo", "Registro feito"):
        assert sensitive(t), t
    for t in ("Bom dia, pessoal!", "Boa tarde, equipe", "Anotado, obrigada"):
        assert not sensitive(t), t
    _unlock(env)
    adapter, calls, _ = _adapter(monkeypatch)
    r = await adapter.send(GESTAO, "O serviço sai por quinhentos")  # no source, no action: refused draft
    await _drain()
    assert not r.success and "rascunho recusado" in r.error and calls == []


def test_r2_f4_two_senders_reserve_distinct_ticks(tmp_path):
    from plugins.platforms.whatsapp.group_guard import GroupRhythm
    clock, path = _Clock(), tmp_path / "whatsapp-group-rhythm.json"
    a = GroupRhythm(clock=clock, rng=lambda x, y: 240.0, path=path)
    b = GroupRhythm(clock=clock, rng=lambda x, y: 240.0, path=path)  # gateway + sender, same group
    a.on_message(GESTAO)
    w1, w2 = a.send_wait(GESTAO, tick=True), b.send_wait(GESTAO, tick=True)
    assert w1 == 240.0 and w2 >= w1 + 60  # the second waits for the next tick, never the same one


@pytest.mark.asyncio
async def test_r2_f8_standalone_dm_is_refused_inside_raquel_turn(env, monkeypatch):
    import aiohttp
    import hermes_scope

    from plugins.platforms.whatsapp import adapter as mod

    def _boom(*a, **k):
        raise AssertionError("standalone must not open a session for a DM inside Raquel's turn")
    monkeypatch.setattr(aiohttp, "ClientSession", _boom)
    monkeypatch.setattr(mod, "_read_bridge_token", lambda *a: "MOCK")  # a live bridge: only the gate can stop it
    raquel = env / "profiles" / "raquel"
    raquel.mkdir(parents=True)
    (raquel / ".env").write_text("WHATSAPP_ENABLED=true\n")  # like production: the group keys live only in the root .env
    from agent import secret_scope
    mtok = secret_scope.set_multiplex_context(True)  # multiplexed: a scoped miss never falls back to os.environ
    tok = hermes_scope.push_state(home=str(raquel), secrets=hermes_scope.BoundSecrets({}, str(raquel)))
    try:
        for chat in (DM, "5511999990000@lid"):
            out = await mod._standalone_send(PlatformConfig(enabled=True, extra={}), chat, "Bom dia")
            assert "whatsapp_group_send_lock" in str(out) and "nothing was sent" in str(out), chat
    finally:
        hermes_scope.pop_state(tok)
        secret_scope.reset_multiplex_context(mtok)


# ── revisão independente 3 (A, C) ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_r3_a_unicode_content_is_never_courtesy(env, monkeypatch):
    from plugins.platforms.whatsapp.group_guard import sensitive
    for t in ("￥五百", "💰١٠٠", "￥５００", "💰⑤⓪⓪", "五百", "٣", "€", "👍", "Ｂｏｍ ｄｉａ", "Bom dia 🙂",
              "Добрый день", "", "   ", "!!", None):
        assert sensitive(t), repr(t)
    for t in ("Bom dia, pessoal!", "Olá, equipe", "Agradeço!", "*Bom dia*"):
        assert not sensitive(t), t  # Latin letters with accents on allowlisted words still pass
    _unlock(env)
    adapter, calls, _ = _adapter(monkeypatch)
    for t in ("￥五百", "💰١٠٠"):
        r = await adapter.send(GESTAO, t)
        assert not r.success and "rascunho recusado" in r.error, t
    await _drain()
    assert calls == []


@pytest.mark.asyncio
async def test_r3_c_same_adapter_concurrent_replies_become_distinct_minutas(env, monkeypatch):
    from plugins.platforms.whatsapp.group_minuta import Fila
    _unlock(env)
    adapter, calls, _ = _adapter(monkeypatch)
    out = await asyncio.gather(adapter.send(GESTAO, RASCUNHO), adapter.send(GESTAO, RASCUNHO.replace("bloco B", "bloco C")))
    await _drain()
    assert not any(r.success for r in out) and calls == []
    assert len({m["id"] for m in Fila(env).todas()}) == 2


def test_r14_conversation_ends_after_15_min_without_message(env, monkeypatch):
    """Alê, 08/12: fim da conversa aos 15 min sem mensagem nova (era 30), default e adapter sem env."""
    from plugins.platforms.whatsapp.group_guard import GroupRhythm
    monkeypatch.delenv("WHATSAPP_GROUP_IDLE_END_SECONDS", raising=False)
    clock = _Clock()
    r = GroupRhythm(clock=clock, rng=lambda a, b: 180.0)  # default, sem idle_end explícito
    r.on_message(GESTAO)
    clock.t += 14 * 60
    assert r.active(GESTAO), "14 min sem mensagem: ainda aberta"
    clock.t += 60
    assert not r.active(GESTAO), "15 min sem mensagem: encerrada"
    adapter, _, _ = _adapter(monkeypatch)
    assert adapter._group_rhythm.idle_end == 15 * 60
