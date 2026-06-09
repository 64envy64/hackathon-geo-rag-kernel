"""Map a natural-language query to a FACTS exact-match lookup. Rule-based: detect the
parameter (and any well/formation entity) in the question, then query the store."""
from __future__ import annotations

from app.schemas.facts import Fact
from app.schemas.query import QueryRequest

from .extract import PARAM_LEX, _entity
from .store import FactsStoreProtocol


def query_parameter(question: str) -> str | None:
    low = question.lower()
    for key, canon in PARAM_LEX.items():
        if key in low:
            return canon
    return None


def facts_for_query(req: QueryRequest, store: FactsStoreProtocol, limit: int = 5) -> list[Fact]:
    """Numeric/table questions hit FACTS FIRST (exact). Returns [] when the question has no
    parameter keyword (then plain hybrid retrieval handles it)."""
    param = query_parameter(req.question)
    if not param:
        return []
    entity = _entity(req.question) or None
    return store.lookup(parameter=param, entity=entity,
                        doc_ids=req.filters.doc_ids or None, tenant_id=req.tenant_id, limit=limit)
