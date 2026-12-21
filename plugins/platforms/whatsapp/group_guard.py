"""Group send lock + Telegram mirror for the WhatsApp groups a secondary profile follows (Raquel, MENSURA).

Inert unless ``WHATSAPP_GROUP_SEND_CHATS`` names group JIDs (read once at adapter init, in the owning
profile's scope). Once active, every send to a group-like destination (any ``@g.us`` case, or the id of a
listed group under another suffix such as ``@lid``) is refused while the lock is ON (the default: fail
closed). The lock turns OFF only while ``<profile home>/whatsapp-group-send.unlocked`` exists, and then
only the listed groups, spelled exactly, may receive. Outside the Raquel turn DMs are not touched; inside
it (``contained=True``) every destination outside the list is refused, DMs included.
"""

from __future__ import annotations

import fcntl  # windows-footgun: ok — POSIX-only group persistence; unsupported import fails closed
import json
import math
import os
import random
import re
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Optional

UNLOCK_SENTINEL = "whatsapp-group-send.unlocked"
LOCK_ERROR = "whatsapp_group_send_lock"  # marker in SendResult.error: a refused send, final (no retry/fallback)


def parse_chats(raw: str) -> frozenset[str]:
    return frozenset(c.strip().lower() for c in str(raw or "").split(",") if c.strip().lower().endswith("@g.us"))


def parse_target(raw: str) -> Optional[tuple[str, Optional[str]]]:
    """``"-100123:58"`` → ``("-100123", "58")``; blank → None."""
    raw = str(raw or "").strip()
    if not raw:
        return None
    chat, _, thread = raw.rpartition(":") if raw.count(":") else (raw, "", "")
    return (chat, thread or None) if chat else (raw, None)


def lock_on(home: Path, jid: Optional[str] = None) -> bool:
    """Locked unless the sentinel exists. A sentinel listing group JIDs unlocks only those (Leonard's test
    group); an empty one keeps the old meaning (every listed group). Unreadable → locked."""
    try:
        fd = os.open(Path(home) / UNLOCK_SENTINEL, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:  # missing, symlink, unreadable
        return True
    with os.fdopen(fd, "rb") as f:
        scope = parse_chats(f.read(4096).decode("utf-8", "replace").replace("\n", ","))
    return bool(scope) and str(jid or "").strip() not in scope


def gated(chats: frozenset[str], jid: str, contained: bool = False) -> bool:
    """Whether the group guard applies to *jid*: always inside the Raquel turn, else group-like ids only."""
    j = str(jid or "").strip().lower()
    return bool(chats) and (contained or j.endswith("@g.us") or j.partition("@")[0] in {c.partition("@")[0] for c in chats})


def block_reason(home: Path, chats: frozenset[str], jid: str, contained: bool = False) -> Optional[str]:
    """Why a send to *jid* is refused, or None when allowed. Called again right before every POST."""
    if not gated(chats, jid, contained):
        return None
    if lock_on(home, jid):
        return "trava ligada"
    if str(jid or "").strip() not in chats:  # exact canonical spelling only (no @G.US, no @lid twin)
        return "destino fora da lista liberada"
    return None


def contained(home: Path, profile: Optional[str]) -> bool:
    """True inside the mirror profile's turn (Raquel): the home bound for the turn is its profile dir."""
    home = Path(home)
    return bool(profile) and home.name == profile and home.parent.name == "profiles"


# Fail closed (revisão 2): a reply leaves without Alê's OK only when every word is courtesy or
# acknowledgement. Anything else (a number spelled out, "pode contar conosco", a deadline paraphrase)
# waits. Over-holding costs a delay; under-holding costs a promise in a client group.
_SAFE = frozenset(
    "bom boa bons boas dia tarde noite ola oi pessoal equipe todos todas a o e obrigado obrigada obrigados"
    " obrigadas agradeco recebido recebida recebidos recebidas anotado anotada ciente".split())


_PUNCT = frozenset(" \t\n.,!?;:-'\"()…*_~")


def sensitive(text: str) -> bool:
    """Anything beyond greetings/acknowledgements (price, deadline, commitment...) needs Alê's OK.

    No destructive normalization (revisão 3): each character must be a basic Latin letter (accents
    allowed, per character, via NFD), whitespace or plain punctuation. Any other character (Unicode
    digit, currency, CJK, emoji, Cyrillic, fullwidth...) makes the message sensitive, and so does a
    message with no word at all."""
    plain = []
    for c in str(text or "").lower():
        base = unicodedata.normalize("NFD", c)
        if c in _PUNCT:
            plain.append(" ")
        elif "a" <= base[0] <= "z" and all(unicodedata.category(m) == "Mn" for m in base[1:]):
            plain.append(base[0])
        else:
            return True
    words = "".join(plain).split()
    return not words or not set(words) <= _SAFE


IDLE_END_DEFAULT = 900.0  # Alê, 08/12: conversa encerra após 15 min sem mensagem nova (era 30)


class GroupRhythm:
    """Per-group reply rhythm (Alê, 07/12): a conversation's first reply waits a random 3-5 min;
    while active, what arrived is answered on the next 1-min tick (one batched reply); after
    ``idle_end`` seconds without activity the conversation ends and the next one waits again.
    Proactive sends follow the same rule via :meth:`send_wait`. Clock and rng are injectable.

    With *path*, the state is one JSON file shared by every process (gateway and
    ``whatsapp_group_send.py``) under an exclusive ``flock``, on wall-clock time."""

    def __init__(self, idle_end: float = IDLE_END_DEFAULT, first: tuple[float, float] = (180.0, 300.0), tick: float = 60.0,
                 clock: Optional[Callable[[], float]] = None, rng: Callable[[float, float], float] = random.uniform,
                 path: Optional[Path] = None):
        self.path = Path(path) if path else None
        self.clock = clock or (time.time if self.path else time.monotonic)
        self.idle_end, self.first, self.tick, self.rng = idle_end, first, tick, rng
        # chat -> [anchor (first reply due), last activity, reserved send time]
        self._state: dict[str, list[float]] = {}

    @contextmanager
    def _synced(self):
        if not self.path:
            yield
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600), "r+", encoding="utf-8") as f:  # windows-footgun: ok — POSIX-only locked state has canonical BOM-less UTF-8
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                self._state = {k: [float(x) for x in v] for k, v in json.loads(f.read() or "{}").items()}
            except (ValueError, TypeError, AttributeError):
                self._state = {}  # a torn file restarts the rhythm (waits more, never less)
            yield
            f.seek(0)
            f.truncate()
            json.dump(self._state, f)

    def _active(self, chat: str) -> bool:
        st = self._state.get(chat)
        return bool(st) and self.clock() - st[1] < self.idle_end

    def _start(self, chat: str) -> None:
        now = self.clock()
        self._state[chat] = [now + self.rng(*self.first), now]

    def _delay(self, chat: str) -> float:
        anchor, now = self._state[chat][0], self.clock()
        due = anchor if now <= anchor else anchor + math.ceil((now - anchor) / self.tick) * self.tick
        return max(0.0, due - now)

    def active(self, chat: str) -> bool:
        with self._synced():
            return self._active(chat)

    def on_message(self, chat: str) -> None:
        with self._synced():
            if self._active(chat):
                self._state[chat][1] = self.clock()
            else:
                self._start(chat)

    def delay(self, chat: str) -> float:
        """Seconds until the batch for *chat* may flush (the anchor, then each 1-min tick)."""
        with self._synced():
            return self._delay(chat)

    def send_wait(self, chat: str, tick: bool = False) -> float:
        """Seconds a send to *chat* must wait (a proactive send opens a conversation). ``tick=True``
        (out-of-band sender) also aligns an active conversation to its next 1-min check. The send time is
        reserved in the shared state: any later send (same instance, another task, gateway or sender) gets
        a later tick, never the same one: one batch per group per minute."""
        with self._synced():
            if not self._active(chat):
                self._start(chat)
            st, now = self._state[chat], self.clock()
            due = now + (self._delay(chat) if tick else max(0.0, st[0] - now))
            reserved = st[2] if len(st) > 2 else -math.inf
            # ponytail: a reply split in chunks also waits a tick per chunk (slower, never faster)
            due = max(due, reserved + self.tick)  # this tick is taken: the next one
            self._state[chat] = st[:2] + [due]  # reserved before anyone sleeps
            return due - now

    # ── 2 messages per hour per group, unless Raquel was mentioned since the last send (Alê, 08/12) ──

    def mention(self, chat: str) -> None:
        with self._synced():
            self._state[f"mencao:{chat}"] = [self.clock()]

    def _mentioned(self, chat: str) -> bool:
        sent = self._state.get(f"envios:{chat}") or [-math.inf]
        return (self._state.get(f"mencao:{chat}") or [-math.inf])[0] > max(sent)

    def mentioned(self, chat: str) -> bool:
        """Raquel was mentioned (or replied to) after the group's last send."""
        with self._synced():
            return self._mentioned(chat)

    def cap_reached(self, chat: str, limit: int = 2, window: float = 3600.0) -> bool:
        with self._synced():
            now = self.clock()
            sent = [t for t in self._state.get(f"envios:{chat}", []) if now - t < window]
            return len(sent) >= limit and not self._mentioned(chat)

    def count_send(self, chat: str, window: float = 3600.0) -> None:
        with self._synced():
            now = self.clock()
            self._state[f"envios:{chat}"] = [t for t in self._state.get(f"envios:{chat}", []) if now - t < window] + [now]

    def touch(self, chat: str) -> None:
        with self._synced():
            if chat in self._state:
                self._state[chat][1] = self.clock()
