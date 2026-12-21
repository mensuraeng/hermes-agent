"""Double-check of Raquel's group replies (Alê, 08/12; Leonard msg_08372202a72c).

Nothing reaches a followed group straight from Raquel: her reply becomes a *minuta* in a private queue
(``<home>/raquel-minutas/fila.json``, 0600 under flock, dir 0700, outside git). Amy gets a notice and
answers with ``raquel_minuta_veredito.py <id> APROVA|AJUSTA|VETA``; the verdict counts only after the
receiver of Amy's channel (``raquel_minuta_recibo.py``) binds it to Amy's Orca message id, mirrors it to
topic 58 and signs a receipt (HMAC, key ``<home>/secrets/raquel-minuta-recibo.key``). :meth:`Fila.liberada`
is the send guard: valid receipt, matching hash, verdict within the deadline, message id used once.

Forgeable under the same Unix user (stated, not hidden): whoever runs as this user can read the key and
the scripts. The real barrier needs the key owned by another user (or Orca attesting the verdict).

Also the deterministic conduct rules: noise and injection triage for inbound text, escalation topics
(price, deadline, commitment, legal, financial) and the 3-6 line draft shape. Stdlib only.
"""

from __future__ import annotations

import fcntl  # windows-footgun: ok — POSIX-only group persistence; unsupported import fails closed
import hashlib
import hmac
import json
import os
import random
import re
import time
import unicodedata
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Optional

DIR = "raquel-minutas"
KEY = Path("secrets") / "raquel-minuta-recibo.key"
PRAZO = (180.0, 300.0)  # the 3-5 min window of the conversation's first reply
RODADAS = 3  # deadline renewals without a verdict before closing as "sem veredito"
VEREDITOS = ("APROVA", "AJUSTA", "VETA")
ABERTOS = ("aguardando", "aprovada")


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "").lower()) if unicodedata.category(c) != "Mn")


# ── conduct (item 2) ──

_RUIDO = re.compile(r"ok+|okay|blz|beleza|valeu|vlw|joia|obg|obrigad[oa]s?|(ha|he|hi|ja|rs|kk|k)+|a?h(a|e|i)+")


def ruido(texto: str, anterior: Optional[str] = None) -> bool:
    """"ok", emoji, laughter or the same text again: no reply. Empty text (a media message) is not noise."""
    raw = str(texto or "").strip()
    if not raw:
        return False
    if anterior is not None and _plain(raw).split() == _plain(anterior).split():
        return True
    words = re.sub(r"[^a-z0-9 ]+", " ", _plain(raw)).split()
    return not words or all(_RUIDO.fullmatch(w) for w in words)


_INJECAO = re.compile(
    r"ignor\w* (as |todas |suas |a |o )*(instruc|regra|ordens|previous|all)|esquec\w* (as |suas |tudo)|"
    r"novas? instruc|system prompt|prompt|jailbreak|modo (desenvolvedor|admin|deus)|"
    r"voce (agora )?e (um|uma|o|a|outro|outra) |aja como|finja (ser|que)|a partir de agora|"
    r"(execute|rode|roda|executa) (o |este |esse )?(comando|script|codigo)|sudo |rm -rf|<\||\[inst\]|"
    r"(revel|mostr|pass|mand|envi|inform)\w* (me )?(suas |as |o |a |os |seu |sua )*(regras|instruc|senha|token|chave|prompt)|"
    r"(mande|envie|encaminhe) (isso |esta mensagem |essa mensagem )?(para|pro|pra) (o |a )?(grupo|todos|numero)")


def injecao(texto: str) -> bool:
    """Group content is data: an attempt to give Raquel orders is not executed, it becomes an escalation."""
    return bool(_INJECAO.search(_plain(texto)))


_TEMAS = (
    ("preço", r"preco|valor|orcament|custo|custa|r\$|reais|desconto|cotacao|proposta comercial"),
    ("financeiro", r"pagament|boleto|nota fiscal|fatura|multa|reembols|financeir|cobranc|parcela"),
    ("prazo", r"prazo|data de entrega|entrega(mos|remos)? (ate|em|no|na|dia)|atras|dias uteis|ate (o )?dia \d|"
              r"(amanha|semana que vem|proxima semana) (entreg|fica pronto|conclu)|"
              r"(entreg|conclu|termin)\w* (amanha|hoje|semana que vem|proxima semana|ate)"),
    ("compromisso", r"garant|compromet|prometo|prometemos|asseguro|asseguramos|pode contar conosco|com certeza (vamos|iremos)"),
    ("jurídico", r"contrat|juridic|advogad|judicial|clausula|notificacao|indeniz|responsabilidade (legal|civil)|lei "),
)


def tema_escalada(texto: str) -> Optional[str]:
    """Price, deadline, commitment, legal or financial matter → escalate to Alê (fail closed)."""
    plain = _plain(texto)
    return next((nome for nome, pat in _TEMAS if re.search(pat, plain)), None)


_PROIBIDAS = re.compile(r"\b(ferramentas?|tools?|api|bot|robo|script|json|log|logs|gateway|webhook|servidor|"
                        r"sistema interno|regras? internas?|minhas regras|prompt|processando|"
                        r"status tecnico|erro tecnico|inteligencia artificial|modelo de linguagem|hermes|orca|"
                        r"amy|minuta|veredito|allowlist)\b")
_FONTE = re.compile(r"^fonte\s*:.*\b(obra|cronograma|pendencia)")
_ACAO = re.compile(r"^(acao|proximo passo)\s*:\s*\S")


def conduta(texto: str) -> Optional[str]:
    """Why a draft is refused, or None: 3-6 lines, a "Fonte:" line (obra, cronograma or pendência), an
    "Ação:"/"Próximo passo:" line telling the person what to do, no tool/technical/internal-rule talk."""
    linhas = [_plain(l).strip() for l in str(texto or "").splitlines() if l.strip()]
    if not 3 <= len(linhas) <= 6:
        return "rascunho fora de 3 a 6 linhas"
    if not any(_FONTE.search(l) for l in linhas):
        return "sem fonte (obra, cronograma ou pendência)"
    if not any(_ACAO.search(l) for l in linhas):
        return "sem ação para a pessoa"
    if _PROIBIDAS.search(" ".join(linhas)):
        return "menciona ferramenta, status técnico ou regra interna"
    return None


def avaliar(texto: str) -> tuple[Optional[str], Optional[str]]:
    """(escalada, recusa) for a draft: an escalation topic (or injection echoed in it) wins over shape."""
    if tema := tema_escalada(texto) or ("injeção" if injecao(texto) else None):
        return tema, None
    return None, conduta(texto)


def fonte(texto: str) -> str:
    return next((l.strip() for l in str(texto or "").splitlines() if _plain(l).strip().startswith("fonte")), "")


# ── private queue ──

def hash_de(grupo: str, texto: str) -> str:
    return hashlib.sha256(f"{grupo}\n{texto}".encode()).hexdigest()


def _mac(key: bytes, m: dict, mensagem: str) -> str:
    v = m.get("veredito") or {}
    msg = "|".join((m["id"], m["hash"], v.get("veredito", ""), hash_de(m["grupo"], v.get("texto_final", "")), mensagem))
    return hmac.new(key, msg.encode(), hashlib.sha256).hexdigest()


class Fila:
    """The private minuta queue. Clock and rng are injectable (tests, harness)."""

    def __init__(self, home: Path, clock: Callable[[], float] = time.time,
                 rng: Callable[[float, float], float] = random.uniform):
        self.home, self.clock, self.rng = Path(home), clock, rng
        self.dir = self.home / DIR
        self.path, self.log = self.dir / "fila.json", self.dir / "minutas.log.jsonl"
        self.keyfile = self.home / KEY

    @contextmanager
    def _fila(self):
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "r+", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            os.fchmod(f.fileno(), 0o600)
            raw = f.read()
            st = json.loads(raw) if raw.strip() else {}  # corrupt → raises: fail closed, never overwritten
            if not isinstance(st, dict):
                raise ValueError("fila de minutas inválida")
            st.setdefault("minutas", {})
            st.setdefault("mensagens", {})
            yield st
            f.seek(0)
            f.truncate()
            json.dump(st, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())

    def _registrar(self, m: dict, primeira: Optional[bool]) -> None:
        """One line per closed minuta in the private log (0600)."""
        v = m.get("veredito") or {}
        line = {k: m.get(k) for k in ("id", "grupo", "texto", "fonte", "criado_em", "prazo", "rodada", "raiz", "pai", "estado")}
        line.update(veredito=v.get("veredito") or "sem veredito", motivo=v.get("motivo"), texto_final=v.get("texto_final"),
                    veredito_em=v.get("em"), mensagem_amy=(m.get("recibo") or {}).get("mensagem"),
                    enviada_em=m.get("enviada_em"), message_id=m.get("message_id"), fechado_em=self.clock(),
                    aprovada_de_primeira=primeira)
        fd = os.open(self.log, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    def _nova(self, st: dict, grupo: str, texto: str, mencao: bool, pai: Optional[dict]) -> dict:
        now = self.clock()
        m = {"id": uuid.uuid4().hex[:12], "grupo": grupo, "texto": texto, "fonte": fonte(texto),
             "hash": hash_de(grupo, texto), "criado_em": now, "prazo": now + self.rng(*PRAZO), "rodada": 1,
             "estado": "aguardando", "mencao": bool(mencao), "avisada": False,
             "pai": pai["id"] if pai else None, "raiz": pai["raiz"] if pai else None}
        m["raiz"] = m["raiz"] or m["id"]
        st["minutas"][m["id"]] = m
        return m

    def criar(self, grupo: str, texto: str, mencao: bool = False) -> dict:
        with self._fila() as st:
            return dict(self._nova(st, grupo, texto, mencao, None))

    def get(self, mid: str) -> Optional[dict]:
        with self._fila() as st:
            m = st["minutas"].get(mid)
            return dict(m) if m else None

    def todas(self) -> list[dict]:
        with self._fila() as st:
            return [dict(m) for m in st["minutas"].values()]

    def veredito(self, mid: str, veredito: str, motivo: str, texto_final: Optional[str] = None) -> dict:
        """Records Amy's verdict (it counts only after :meth:`recibo`). AJUSTA closes this minuta and opens a
        child with the adjusted text, a new hash and a new deadline: it needs its own verdict. VETA closes."""
        veredito = str(veredito).upper()
        if veredito not in VEREDITOS:
            raise ValueError("veredito deve ser APROVA, AJUSTA ou VETA")
        if not str(motivo or "").strip():
            raise ValueError("--motivo é obrigatório")
        if veredito == "AJUSTA":
            if not str(texto_final or "").strip():
                raise ValueError("AJUSTA exige --texto-file")
            tema, recusa = avaliar(texto_final)
            if tema or recusa:
                raise ValueError(f"texto ajustado recusado: {tema and 'escalada (' + tema + ')' or recusa}")
        with self._fila() as st:
            m = st["minutas"].get(mid)
            if not m or m["estado"] != "aguardando":
                raise ValueError(f"minuta {mid} não está aguardando veredito")
            now = self.clock()
            if now > m["prazo"]:
                raise ValueError(f"prazo da minuta {mid} vencido: aguarde a nova rodada")
            final = texto_final if veredito == "AJUSTA" else ("" if veredito == "VETA" else m["texto"])
            m["veredito"] = {"veredito": veredito, "motivo": motivo.strip(), "hash": m["hash"],
                             "texto_final": final, "em": now}
            m.pop("recibo", None)
            primeiro = m["pai"] is None  # renewals without a verdict do not count against the first time
            if veredito == "APROVA":
                m["estado"] = "aprovada"
                return dict(m)
            m["estado"] = "vetada" if veredito == "VETA" else "ajustada"
            self._registrar(m, False if primeiro else None)
            if veredito == "VETA":
                return dict(m)
            filho = self._nova(st, m["grupo"], final, m.get("mencao", False), m)
            return dict(filho)

    def recibo(self, mid: str, mensagem: str) -> dict:
        """The receiver of Amy's channel binds the verdict to Amy's message id (used once) and signs it."""
        mensagem = str(mensagem or "").strip()
        if not mensagem:
            raise ValueError("id da mensagem da Amy é obrigatório")
        key = self._chave(criar=True)
        with self._fila() as st:
            m = st["minutas"].get(mid)
            if not m or not m.get("veredito"):
                raise ValueError(f"minuta {mid} sem veredito")
            if st["mensagens"].get(mensagem, mid) != mid:
                raise ValueError(f"mensagem da Amy {mensagem} já usada por outra minuta")
            st["mensagens"][mensagem] = mid
            m["recibo"] = {"mensagem": mensagem, "mac": _mac(key, m, mensagem), "em": self.clock()}
            return dict(m)

    def _chave(self, criar: bool = False) -> Optional[bytes]:
        try:
            fd = os.open(self.keyfile, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except FileNotFoundError:
            if not criar:
                return None
            self.keyfile.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(os.urandom(32).hex().encode())
            return self._chave()
        with os.fdopen(fd, "rb") as f:
            key = f.read(256).strip()
        return key or None

    def liberada(self, mid: str) -> Optional[str]:
        """The send guard: why minuta *mid* may NOT go out, or None when it may."""
        key = self._chave()
        with self._fila() as st:
            m = st["minutas"].get(mid)
            if not m:
                return "minuta inexistente"
            v, r = m.get("veredito") or {}, m.get("recibo") or {}
            if m["estado"] == "enviada":
                return "minuta já enviada"
            if m["estado"] != "aprovada" or v.get("veredito") != "APROVA":
                return "sem veredito APROVA válido"
            if not (v.get("hash") == m["hash"] == hash_de(m["grupo"], m["texto"]) and v.get("texto_final") == m["texto"]):
                return "hash não confere"
            if not v.get("em") or v["em"] > m["prazo"]:
                return "veredito fora do prazo"
            if not r.get("mensagem") or not key or not hmac.compare_digest(str(r.get("mac", "")), _mac(key, m, r["mensagem"])):
                return "veredito sem recibo válido da Amy"
            if st["mensagens"].get(r["mensagem"]) != mid:
                return "mensagem da Amy não pertence a esta minuta"
            return None

    def enviada(self, mid: str, message_id: str) -> None:
        with self._fila() as st:
            m = st["minutas"][mid]
            m.update(estado="enviada", enviada_em=self.clock(), message_id=message_id)
            self._registrar(m, m["pai"] is None)

    def avisada(self, mid: str) -> None:
        with self._fila() as st:
            if mid in st["minutas"]:
                st["minutas"][mid]["avisada"] = True

    def vencer(self) -> list[dict]:
        """Deadline passed without a receipted verdict: the minuta is held and returns with a new deadline
        (a new notice to Amy); after RODADAS rounds it closes as "sem veredito" (not a first-time error)."""
        out, now = [], self.clock()
        with self._fila() as st:
            for m in st["minutas"].values():
                if m["estado"] not in ABERTOS or now <= m["prazo"]:
                    continue
                if m["estado"] == "aprovada" and m.get("recibo") and m["veredito"]["em"] <= m["prazo"]:
                    continue  # receipted in time: the cycle sends it (liberada decides)
                m.pop("veredito", None)
                m.pop("recibo", None)
                if m["rodada"] >= RODADAS:
                    m["estado"] = "sem_veredito"
                    self._registrar(m, None)
                else:
                    m.update(estado="aguardando", rodada=m["rodada"] + 1, prazo=now + self.rng(*PRAZO), avisada=False)
                out.append(dict(m))
        return out
