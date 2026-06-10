"""FACTS store behind a protocol. InMemory reference mirrors the chunk index exactly:
replace-on-reingest by generation_id (upsert new, then deactivate other generations), so stale
numeric facts never accumulate. PostgresFactsStore (app.stores.pg) implements the same protocol
on a shared `facts` table so facts written by the worker process are visible to the API process.
Backend selection follows STORE_BACKEND (auto | memory | postgres, fail-closed strict mode)."""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.schemas.facts import Fact


@runtime_checkable
class FactsStoreProtocol(Protocol):
    def upsert(self, facts: list[Fact]) -> int: ...
    def deactivate_document_except(self, doc_id: str, keep_generation: str) -> int: ...
    def count(self, only_active: bool = True) -> int: ...
    def lookup(self, parameter: str | None = None, entity: str | None = None, unit: str | None = None,
               doc_ids: list[str] | None = None, tenant_id: str = "default", limit: int = 10) -> list[Fact]: ...


class _FItem:
    __slots__ = ("fact", "active")

    def __init__(self, fact: Fact):
        self.fact = fact
        self.active = True


class InMemoryFactsStore:
    name = "in-memory-facts"

    def __init__(self):
        self._facts: dict[str, _FItem] = {}

    def upsert(self, facts: list[Fact]) -> int:
        for f in facts:
            self._facts[f.fact_id] = _FItem(f)
        return len(facts)

    def deactivate_document_except(self, doc_id: str, keep_generation: str) -> int:
        n = 0
        for it in self._facts.values():
            if it.fact.doc_id == doc_id and it.active and it.fact.generation_id != keep_generation:
                it.active = False
                n += 1
        return n

    def count(self, only_active: bool = True) -> int:
        return sum(1 for it in self._facts.values() if it.active or not only_active)

    def lookup(self, parameter=None, entity=None, unit=None, doc_ids=None,
               tenant_id="default", limit=10) -> list[Fact]:
        out = []
        for it in self._facts.values():
            if not it.active:
                continue
            f = it.fact
            if f.tenant_id != tenant_id:
                continue
            if doc_ids and f.doc_id not in doc_ids:
                continue
            if parameter and parameter.lower() not in f.parameter.lower():
                continue
            if entity and entity.lower() not in (f.entity or "").lower():
                continue
            if unit and (f.unit or "") != unit:
                continue
            out.append(f)
        # higher confidence first, deterministic tiebreak by fact_id
        out.sort(key=lambda f: (-f.confidence, f.fact_id))
        return out[:limit]


_store: FactsStoreProtocol | None = None


def get_facts_store() -> FactsStoreProtocol:
    """Same auto/strict selection as the document store (one STORE_BACKEND knob)."""
    global _store
    if _store is None:
        from app.settings import get_settings
        from app.stores import select_store_backend
        s = get_settings()
        if select_store_backend(s) == "postgres":
            from app.stores.pg import PostgresFactsStore  # lazy: needs the 'stores' extra
            _store = PostgresFactsStore(s.postgres_dsn)
        else:
            _store = InMemoryFactsStore()
    return _store


def reset_facts_store() -> None:
    global _store
    _store = None
