"""Route-receipt audit. One record per model call — the compliance money-shot.
In-memory sink for the skeleton; swap for a Postgres-backed sink via the same interface."""
from __future__ import annotations

import hashlib
from collections import deque
from typing import Protocol

from pydantic import BaseModel, Field


class RouteReceipt(BaseModel):
    receipt_id: str
    ts: str
    task: str
    model_id: str
    provider: str
    quantization: str = "unknown"
    supported_params: list[str] = Field(default_factory=list)
    context_length: int = 0
    egress_mode: str = "none"      # none|local|remote|remote-simulated
    inference_mode: str = "remote"
    prompt_sha256: str = ""
    in_tokens: int = 0
    out_tokens: int = 0
    latency_ms: int = 0
    stub: bool = False

    @staticmethod
    def hash_prompt(messages: list[dict]) -> str:
        blob = "".join(m.get("content", "") if isinstance(m.get("content"), str) else "" for m in messages)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class AuditSink(Protocol):
    def record(self, receipt: RouteReceipt) -> None: ...
    def recent(self, limit: int = 50) -> list[RouteReceipt]: ...


class InMemoryAuditSink:
    def __init__(self, maxlen: int = 1000) -> None:
        self._items: deque[RouteReceipt] = deque(maxlen=maxlen)

    def record(self, receipt: RouteReceipt) -> None:
        self._items.append(receipt)

    def recent(self, limit: int = 50) -> list[RouteReceipt]:
        return list(self._items)[-limit:][::-1]


_sink: AuditSink | None = None


def get_audit_sink() -> AuditSink:
    """Postgres-backed `model_call_audit` sink when STORE_BACKEND selects postgres
    (auto+probe or strict); in-memory ring otherwise. RouteReceipt schema is unchanged."""
    global _sink
    if _sink is None:
        from app.settings import get_settings
        from app.stores import select_store_backend
        s = get_settings()
        if select_store_backend(s) == "postgres":
            from app.stores.pg import PostgresAuditSink  # lazy: needs the 'stores' extra
            _sink = PostgresAuditSink(s.postgres_dsn)
        else:
            _sink = InMemoryAuditSink()
    return _sink


def reset_audit_sink() -> None:
    global _sink
    _sink = None
