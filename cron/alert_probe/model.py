"""Private authorization and public, opaque probe identifiers."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Literal


Lane = Literal["normal", "failure"]


def handle(value: Any, prefix: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(prefix + r"_[a-f0-9]{32}", value):
        raise ValueError("invalid opaque reference")
    return value


def instant(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("invalid timestamp")
    return float(value)


@dataclass(frozen=True)
class Approval:
    probe_id: str
    approval_ref: str
    job_id: str
    lane: Lane
    home: str
    valid_from: float
    valid_until: float
    # Native destination stays in the private file/journal, never public output.
    target: dict[str, Any]

    @classmethod
    def parse(cls, data: dict[str, Any]) -> Approval:
        fields = {"probe_id", "approval_ref", "job_id", "lane", "home", "valid_from",
                  "valid_until", "target", "approved_by", "recipient_role", "target_kind"}
        if (set(data) != fields or data["approved_by"] != "leonard"
                or data["recipient_role"] != "ale" or data["target_kind"] != "operator_dm"
                or data["lane"] not in ("normal", "failure")
                or not isinstance(data["job_id"], str)
                or not re.fullmatch(r"[a-f0-9]{12}", data["job_id"])
                or not isinstance(data["home"], str)):
            raise ValueError("invalid private approval")
        start, end = instant(data["valid_from"]), instant(data["valid_until"])
        if not 0 < end - start <= 120:
            raise ValueError("invalid approval window")
        target = data["target"]
        if (not isinstance(target, dict) or set(target) != {"platform", "chat_id", "thread_id"}
                or not isinstance(target["platform"], str)
                or not isinstance(target["chat_id"], str) or not target["chat_id"]
                or target["thread_id"] is not None and not isinstance(target["thread_id"], str)):
            raise ValueError("invalid private destination")
        return cls(handle(data["probe_id"], "probe"), handle(data["approval_ref"], "apr"),
                   data["job_id"], data["lane"], data["home"], start, end, dict(target))

    def check_window(self, now: float) -> None:
        if not self.valid_from <= now <= self.valid_until:
            raise ValueError("probe window is closed")


def target_key(target: dict[str, Any]) -> dict[str, Any]:
    return {"platform": str(target["platform"]).lower(), "chat_id": str(target["chat_id"]),
            "thread_id": target.get("thread_id")}


def payload(probe_id: str, job_id: str, execution_id: str, created_at: float) -> str:
    # No arbitrary payload, job output, incident, link or customer material.
    return ("TESTE — alerta operacional; sem incidente e sem ação sobre clientes.\n"
            f"Sonda: {probe_id}\nOrigem: {job_id}\nExecução: {execution_id}\n"
            f"Criado em (UTC epoch): {created_at:.6f}\n"
            "Alê: confirme o recebimento identificando esta sonda e execução.")
