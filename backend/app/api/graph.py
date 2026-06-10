"""Read-only graph API for the subgraph view. No arbitrary Cypher — only entity lookup,
neighborhood, and a question->subgraph route (graph as a router to evidence)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas.entities import Entity
from app.schemas.query import QueryRequest
from app.services.graph.community import build_community_summaries
from app.services.graph.store import get_graph_store
from app.services.retrieval.graph_retriever import graph_for_query

router = APIRouter(prefix="/graph", tags=["graph"])


@router.get("/entities", response_model=list[Entity])
def list_entities(name: str | None = None, type: str | None = None, tenant_id: str = "default",
                  limit: int = 20) -> list[Entity]:
    return get_graph_store().find_entities(name=name, entity_type=type, tenant_id=tenant_id, limit=limit)


@router.get("/entities/{entity_id}", response_model=Entity | None)
def get_entity(entity_id: str) -> Entity | None:
    return get_graph_store().get_entity(entity_id)


@router.get("/neighborhood/{entity_id}")
def neighborhood(entity_id: str, depth: int = 1) -> dict:
    store = get_graph_store()
    if store.get_entity(entity_id) is None:
        raise HTTPException(status_code=404, detail="entity not found")
    sub = store.neighborhood(entity_id, depth=depth)
    return {
        "entities": [e.model_dump() for e in sub["entities"]],
        "relations": [r.model_dump() for r in sub["relations"]],
    }


@router.get("/communities")
def communities(tenant_id: str = "default", limit: int = 20, depth: int = 4) -> dict:
    """Evidence-backed connected-component/ego summaries for the graph panel."""
    return {
        "method": "deterministic_evidence_backed_v1",
        "communities": build_community_summaries(
            tenant_id=tenant_id,
            limit=max(1, min(limit, 100)),
            depth=max(1, min(depth, 8)),
        ),
    }


@router.post("/search")
def search(req: QueryRequest) -> dict:
    """Question -> the entity multi-hop subgraph + the evidence chunks it routes to."""
    g = graph_for_query(req)
    return {
        "entities": [e.model_dump() for e in g["entities"]],
        "relations": [r.model_dump() for r in g["relations"]],
        "evidence": [{"doc_id": c.doc_id, "page_number": c.page_number, "quote": c.text,
                      "bbox": c.bbox.model_dump() if c.bbox else None} for c in g["evidence"]],
        "community_summaries": g.get("community_summaries", []),
    }
