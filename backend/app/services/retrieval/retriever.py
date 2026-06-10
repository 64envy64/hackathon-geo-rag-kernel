"""Hybrid retriever over the index (backend-agnostic via IndexProtocol/SearchHit). Returns
RetrievedChunks carrying the LOCAL citation target (page + bbox) so answers cite a page-region,
never the model's output.

Citation bbox is chosen by lexical overlap of the query with each source block's text (not just
the first bbox), and ALL candidate regions are returned. FACTS exact-match stays first for
numeric questions; accurate mode reranks at most 20 hybrid candidates."""
from __future__ import annotations

from dataclasses import dataclass

from app.schemas.chunks import BBoxRef
from app.schemas.query import QueryMode, QueryRequest, RetrievalTrace, RetrievedChunk
from app.services.facts.lookup import facts_for_query
from app.services.facts.store import get_facts_store
from app.services.indexing.embedder import get_embedder
from app.services.indexing.index import get_index
from app.services.rerank import StubReranker, get_reranker
from app.settings import get_settings

from .graph_retriever import graph_for_query
from .router import plan_query

MAX_RERANK_CANDIDATES = 20


@dataclass
class RetrievalConfig:
    """Ablation knobs for the eval baseline ladder. Default == the full production system."""
    retrieval_mode: str = "hybrid"     # hybrid | dense | sparse
    use_rerank: bool | None = None     # None = follow QueryMode; True/False = force
    use_facts: bool = True
    use_graph: bool = True


def _pick_bbox(query_tokens: set[str], refs: list[BBoxRef]):
    """Choose the source block whose text best overlaps the query (defaults to first)."""
    if not refs:
        return None
    best, best_score = refs[0], -1
    for r in refs:
        overlap = len(query_tokens & set((r.text or "").lower().split()))
        if overlap > best_score:
            best, best_score = r, overlap
    return best.bbox


def _rerank_enabled(req: QueryRequest) -> bool:
    """Only explicit accurate mode pays cross-encoder latency. auto keeps fast demo behavior."""
    return req.mode == QueryMode.accurate


def _candidate_cap() -> int:
    configured = get_settings().rerank_candidate_cap
    return max(1, min(configured, MAX_RERANK_CANDIDATES))


def retrieve(req: QueryRequest, config: RetrievalConfig | None = None) -> RetrievalTrace:
    config = config or RetrievalConfig()
    plan = plan_query(req.question, req.mode)
    route = plan.route
    cap = _candidate_cap()
    use_reranker = config.use_rerank if config.use_rerank is not None else _rerank_enabled(req)
    search_k = cap if use_reranker else req.top_k
    embedder = get_embedder()
    qd, qs = embedder.embed_query(req.question)
    hits = get_index().search(
        qd, qs, k=search_k,
        doc_ids=req.filters.doc_ids or None,
        tenant_id=req.tenant_id,
        mode=config.retrieval_mode,
    )
    qtokens = set(req.question.lower().split())
    candidates: list[RetrievedChunk] = []
    for h in hits:
        candidates.append(RetrievedChunk(
            chunk_id=h.chunk_id, doc_id=h.doc_id, page_number=h.page_number, score=h.score,
            text=h.text, text_preview=h.text[:240],
            bbox=_pick_bbox(qtokens, h.bbox_refs),
            bboxes=[r.bbox for r in h.bbox_refs],
            section_path=h.section_path, source=h.source, chunk_type=h.chunk_type,
        ))
    reranked = 0
    reranker_model_id = ""
    rerank_candidate_cap = 0
    if use_reranker and candidates:
        reranker = get_reranker()
        try:
            candidates = reranker.rerank(req.question, candidates[:cap])
        except Exception as exc:  # noqa: BLE001
            if get_settings().reranker_mode != "auto":
                raise
            from app.logging_config import get_logger
            get_logger("retriever").warning("reranker_runtime_fallback_stub",
                                            model_id=reranker.model_id, error=str(exc))
            reranker = StubReranker()
            candidates = reranker.rerank(req.question, candidates[:cap])
        reranked = len(candidates)
        reranker_model_id = reranker.model_id
        rerank_candidate_cap = cap
    candidates = candidates[:req.top_k]
    # FACTS exact-match FIRST for numeric/parameter questions (vector is the backup above).
    facts = facts_for_query(req, get_facts_store()) if config.use_facts else []

    # GRAPH-as-ROUTER: entity multi-hop -> evidence chunks (page+bbox+quote), supplementing hybrid.
    subgraph: dict = {}
    if config.use_graph:
        graph = graph_for_query(req)
        existing = {(c.doc_id, c.page_number, (c.text or "")[:80]) for c in candidates}
        for ev in graph["evidence"]:
            key = (ev.doc_id, ev.page_number, (ev.text or "")[:80])
            if key in existing:
                continue
            # skip a graph clause already contained in a hybrid chunk on the same page (no double-cite)
            if ev.text and any(c.doc_id == ev.doc_id and c.page_number == ev.page_number
                               and ev.text in (c.text or "") for c in candidates):
                continue
            candidates.append(ev)
            existing.add(key)
        subgraph = {
            "entities": [{"id": e.entity_id, "name": e.canonical_name, "type": e.entity_type.value}
                         for e in graph["entities"]],
            "relations": [{"subject": r.subject_entity_id, "predicate": r.predicate.value,
                           "object": r.object_entity_id,
                           "page": r.source_refs[0].page_number if r.source_refs else None,
                           "evidence_refs": len(r.source_refs)} for r in graph["relations"]],
            "community_summaries": graph.get("community_summaries", []),
        }
    return RetrievalTrace(
        route=route, retrieved=len(hits), reranked=reranked,
        reranker_model_id=reranker_model_id, rerank_candidate_cap=rerank_candidate_cap,
        # advisory: the planner's reasoning surfaced for audit/UI; EXECUTION today follows
        # RetrievalConfig + QueryMode (route is used; the use_* flags are not yet wired).
        candidates=candidates, facts=facts, subgraph=subgraph,
        query_plan={**plan.model_dump(), "executed": False, "note": "advisory-only (flags not wired)"},
    )
