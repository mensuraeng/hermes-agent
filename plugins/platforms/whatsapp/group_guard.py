"""Group send lock + Telegram mirror for the WhatsApp groups a secondary profile follows (Raquel, MENSURA).

Inert unless ``WHATSAPP_GROUP_SEND_CHATS`` names group JIDs (read once at adapter init, in the owning
profile's scope). Once active, every send to an ``@g.us`` chat is refused while the lock is ON (the
default: fail closed). The lock turns OFF only while ``<profile home>/whatsapp-group-send.unlocked``
exists, and then only the listed groups may receive. DMs are never touched.
"""

from __future__ import annotations

import math
import random
import re
import time
import unicodedata
from pathlib import Path
from typing import Callable, Optional

UNLOCK_SENTINEL = "whatsapp-group-send.unlocked"
LOCK_ERROR = "whatsapp_group_send_lock"  # marker in SendResult.error: a refused send, final (no retry/fallback)


def parse_chats(raw: str) -> frozenset[str]:
    return frozenset(c.strip() for c in str(raw or "").split(",") if c.strip().endswith("@g.us"))


def parse_target(raw: str) -> Optional[tuple[str, Optional[str]]]:
    """``"-100123:58"`` → ``("-100123", "58")``; blank → None."""
    raw = str(raw or "").strip()
    if not raw:
        return None
    chat, _, thread = raw.rpartition(":") if raw.count(":") else (raw, "", "")
    return (chat, thread or None) if chat else (raw, None)


def lock_on(home: Path) -> bool:
    return not (Path(home) / UNLOCK_SENTINEL).exists()


def block_reason(home: Path, chats: frozenset[str], jid: str) -> Optional[str]:
    """Why a send to *jid* is refused, or None when allowed."""
    if not chats or not str(jid or "").endswith("@g.us"):
        return None
    if lock_on(home):
        return "trava ligada"
    if jid not in chats:
        return "grupo fora da lista liberada"
    return None


_SENSITIVE = re.compile(r"r\$|\b(preco|proposta|orcamento|desconto|prazo|compromisso|comprometo|comprometemos)", re.IGNORECASE)


def sensitive(text: str) -> bool:
    """Price/proposal/deadline/commitment content: needs Alê's OK before it reaches a group."""
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return bool(_SENSITIVE.search(plain))


class GroupRhythm:
    """Per-group reply rhythm (Alê, 07/12): a conversation's first reply waits a random 3-5 min;
    while active, what arrived is answered on the next 1-min tick (one batched reply); after
    ``idle_end`` seconds without activity the conversation ends and the next one waits again.
    Proactive sends follow the same rule via :meth:`send_wait`. Clock and rng are injectable."""

    def __init__(self, idle_end: float = 1800.0, first: tuple[float, float] = (180.0, 300.0), tick: float = 60.0,
                 clock: Callable[[], float] = time.monotonic, rng: Callable[[float, float], float] = random.uniform):
        self.idle_end, self.first, self.tick, self.clock, self.rng = idle_end, first, tick, clock, rng
        self._state: dict[str, list[float]] = {}  # chat -> [anchor (first reply due), last activity]

    def active(self, chat: str) -> bool:
        st = self._state.get(chat)
        return bool(st) and self.clock() - st[1] < self.idle_end

    def _start(self, chat: str) -> None:
        now = self.clock()
        self._state[chat] = [now + self.rng(*self.first), now]

    def on_message(self, chat: str) -> None:
        if self.active(chat):
            self._state[chat][1] = self.clock()
        else:
            self._start(chat)

    def delay(self, chat: str) -> float:
        """Seconds until the batch for *chat* may flush (the anchor, then each 1-min tick)."""
        anchor, now = self._state[chat][0], self.clock()
        due = anchor if now <= anchor else anchor + math.ceil((now - anchor) / self.tick) * self.tick
        return max(0.0, due - now)

    def send_wait(self, chat: str) -> float:
        """Seconds a send to *chat* must wait (a proactive send opens a conversation)."""
        if not self.active(chat):
            self._start(chat)
        return max(0.0, self._state[chat][0] - self.clock())

    def touch(self, chat: str) -> None:
        if chat in self._state:
            self._state[chat][1] = self.clock()
