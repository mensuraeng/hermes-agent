"""Registro de grupo novo do Telegram (carry local Arco, 27/11/2026).

Quando um dono autorizado (TELEGRAM_ALLOWED_USERS) adiciona o bot a um grupo, ou um
grupo já liberado migra para supergrupo, grava chat_id e título em
~/.hermes/state/telegram-grupos-novos.jsonl. O script
~/.hermes/scripts/telegram_grupos_novos.py (launchd WatchPaths) inclui o grupo nas
listas de liberação do config.yaml e pede o reinício. Sem conteúdo de mensagem.
Falha aqui nunca interrompe o processamento do update.
"""

import json
import logging
import os
import time
from pathlib import Path

logger = logging.getLogger(__name__)
ARQ = Path(os.path.expanduser("~/.hermes/state/telegram-grupos-novos.jsonl"))
_VISTOS: set = set()


def _donos() -> set:
    raw = os.getenv("TELEGRAM_ALLOWED_USERS", "")
    return {p.strip() for p in raw.replace(";", ",").split(",") if p.strip()}


def _gravar(reg: dict) -> None:
    ARQ.parent.mkdir(parents=True, exist_ok=True)
    reg["em"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with ARQ.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(reg, ensure_ascii=False) + "\n")


def registrar(update) -> None:
    try:
        cm = getattr(update, "my_chat_member", None)
        if cm is not None:
            chat, quem = cm.chat, cm.from_user
            novo = getattr(cm.new_chat_member, "status", "")
            if chat.type in ("group", "supergroup") and novo in ("member", "administrator") \
                    and quem is not None and str(quem.id) in _donos():
                _gravar({"evento": "adicionado", "chat_id": str(chat.id),
                         "titulo": chat.title or "", "status": novo})
            return
        msg = getattr(update, "message", None)
        if msg is not None and getattr(msg, "migrate_to_chat_id", None):
            _gravar({"evento": "migrado", "de": str(msg.chat.id),
                     "chat_id": str(msg.migrate_to_chat_id), "titulo": msg.chat.title or ""})
            return
        # Dono escreveu num grupo: cobre grupos em que o bot entrou antes deste carry
        # (o aviso de entrada se perdeu). Uma linha por grupo por processo.
        if msg is not None and getattr(msg, "chat", None) is not None \
                and msg.chat.type in ("group", "supergroup") \
                and getattr(msg, "from_user", None) is not None \
                and str(msg.from_user.id) in _donos() and str(msg.chat.id) not in _VISTOS:
            _VISTOS.add(str(msg.chat.id))
            _gravar({"evento": "mensagem_dono", "chat_id": str(msg.chat.id),
                     "titulo": msg.chat.title or ""})
    except Exception:  # nunca derruba a admissão
        logger.warning("[Telegram] novos_grupos: falha ao registrar", exc_info=True)
