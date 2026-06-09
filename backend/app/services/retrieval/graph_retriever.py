"""Graph-as-ROUTER retrieval. A multi-hop question's entities are matched in the graph, traversed
over whitelisted predicates, and the EDGES' source_refs become evidence chunks (page+bbox+quote).
The graph never answers — it only routes to citable chunks; an edge with no chunk yields nothing."""
from __future__ import annotations

from app.schemas.query import QueryRequest, RetrievedChunk
from app.services.facts.extract import _FORMATION, _WELL
from app.services.graph.extract import _SUITE
from app.services.graph.normalize import canonicalize
from app.services.graph.store import get_graph_store


def _question_entities(q: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for m in _WELL.finditer(q):
        out.append((m.group(0), "well"))
    for m in _SUITE.finditer(q):
        out.append((m.group(0), "suite"))
    for m in _FORMATION.finditer(q):
        out.append((m.group(0), "formation"))
    return out


def graph_for_query(req: QueryRequest, max_hops: int = 2, limit: int = 8) -> dict:
    """Returns {entities, relations, evidence: list[RetrievedChunk]}."""
    store = get_graph_store()
    start: list[str] = []
    for name, etype in _question_entities(req.question):
        canon = canonicalize(name, etype)
        for e in store.find_entities(name=canon, entity_type=etype, tenant_id=req.tenant_id):
            # EXACT canonical match for routing (so 'скважина 247' != 'скважина 2470')
            if e.canonical_name == canon and e.entity_id not in start:
                start.append(e.entity_id)
    if not start:
        return {"entities": [], "relations": [], "evidence": []}

    sub = store.traverse(start, max_hops=max_hops)
    seen: set[tuple[str, int, str]] = set()
    evidence: list[RetrievedChunk] = []
    for r in sub["relations"]:
        for sr in r.source_refs:
            key = (sr.doc_id, sr.page_number, (sr.quote or "")[:80])
            if key in seen:
                continue
            seen.add(key)
            evidence.append(RetrievedChunk(
                chunk_id=f"graph:{r.relation_id}", doc_id=sr.doc_id, page_number=sr.page_number,
                score=0.0, text=sr.quote or "", text_preview=(sr.quote or "")[:240],
                bbox=sr.bbox, bboxes=[sr.bbox] if sr.bbox else [], source="graph",
            ))
            if len(evidence) >= limit:
                break
        if len(evidence) >= limit:
            break
    return {"entities": sub["entities"], "relations": sub["relations"], "evidence": evidence}
