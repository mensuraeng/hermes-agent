"""Carry (Raquel nos grupos, revisão 8): logs INFO estáveis, sem PII, com prefixo "raquel_grupos:" para o
script do Leonard contar: (1) mensagem de grupo da allowlist roteada ao perfil raquel; (2) readback concluído,
com o status; (3) cópia ao tópico 58 confirmada. O chat vai com hash_for_log e o grupo pelo nome curto da rota."""
import asyncio
import logging
from types import SimpleNamespace

import pytest

import gateway.run as gateway_run
from gateway.platforms.helpers import hash_for_log
from gateway.profile_routing import parse_profile_routes
from tests.gateway.test_whatsapp_raquel_groups import GALPAO, GESTAO, _adapter, _drain, _unlock, env  # noqa: F401

ROUTES = parse_profile_routes([
    {"name": "raquel-gestao-de-ativos", "platform": "whatsapp", "chat_id": GESTAO, "profile": "raquel"},
    {"name": "raquel-galpao-ida-da-silva", "platform": "whatsapp", "chat_id": GALPAO, "profile": "raquel"},
])


@pytest.fixture
def runner(monkeypatch):
    r = SimpleNamespace(config=SimpleNamespace(profile_routes=ROUTES))
    monkeypatch.setattr(gateway_run, "_gateway_runner_ref", lambda: r)


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("raquel_grupos:")
            and r.levelno == logging.INFO]


@pytest.mark.asyncio
async def test_inbound_roteada_loga_grupo_curto_e_hash(env, runner, monkeypatch, caplog):
    adapter, _, _ = _adapter(monkeypatch)
    with caplog.at_level(logging.INFO):
        adapter._group_mirror_inbound({"chatId": GALPAO, "body": "oi", "senderId": "5511988887777@s.whatsapp.net"})
        adapter._group_mirror_inbound({"chatId": "120363000000000000@g.us", "body": "fora da allowlist"})
        await _drain()
    assert _lines(caplog) == [f"raquel_grupos: mensagem roteada grupo=galpao-ida-da-silva chat={hash_for_log(GALPAO)} perfil=raquel"]
    assert GALPAO not in caplog.text and "5511988887777" not in caplog.text


@pytest.mark.asyncio
async def test_r15_grupo_vira_minuta_sem_envio_nem_readback(env, runner, monkeypatch, caplog):
    """Revisão 15: o gateway não envia mais a grupo (só minuta para a Amy); readback e cópia 💬 só no envio
    da minuta liberada pelo ciclo, nunca aqui. Era test_envio_loga_copia_58_e_readback_com_status."""
    from tests.gateway.test_whatsapp_raquel_groups import RASCUNHO
    _unlock(env)
    adapter, calls, _ = _adapter(monkeypatch)
    adapter._group_confirm_timeout = 0.05
    with caplog.at_level(logging.INFO):
        r = await adapter.send(GESTAO, RASCUNHO)
        await _drain()
        await asyncio.sleep(0.1)
    assert not r.success and "minuta" in (r.error or "")
    assert [c for c in calls if c[1] == "/send"] == []
    assert [l for l in _lines(caplog) if "readback" in l or "cópia 58 confirmada" in l] == []


@pytest.mark.asyncio
async def test_copia_58_falha_nao_loga_confirmada(env, runner, monkeypatch, caplog):
    from tests.gateway.test_whatsapp_raquel_groups import _Telegram
    _unlock(env)
    adapter, _, _ = _adapter(monkeypatch, tg=_Telegram(ok=False))
    with caplog.at_level(logging.INFO):
        await adapter.send(GESTAO, "Bom dia")
        await _drain()
    assert not any("cópia 58" in l for l in _lines(caplog))
