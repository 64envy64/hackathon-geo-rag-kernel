"""Read-only graph API for the subgraph view. No arbitrary Cypher — only entity lookup,
neighborhood, and a question->subgraph route (graph as a router to evidence)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas.entities import Entity
from app.schemas.query import QueryRequest
from app.services.graph.community import build_community_summaries
from app.services.graph.normalize import is_noise_entity
from app.services.graph.store import get_graph_store
from app.services.retrieval.graph_retriever import graph_for_query

router = APIRouter(prefix="/graph", tags=["graph"])


def _clean_subgraph(entities: list, relations: list) -> tuple[list, list]:
    """Drop stopword/fragment nodes (and any edge touching them) so the panel never shows
    'на · месторождение'. Non-destructive: legacy noise stays in the store, just isn't served.
    New ingests don't produce it (see graph.extract is_noise_entity guard)."""
    noise_ids = {e.entity_id for e in entities if is_noise_entity(e.canonical_name)}
    kept_e = [e for e in entities if e.entity_id not in noise_ids]
    kept_r = [r for r in relations
              if r.subject_entity_id not in noise_ids and r.object_entity_id not in noise_ids]
    return kept_e, kept_r


@router.get("/entities", response_model=list[Entity])
def list_entities(name: str | None = None, type: str | None = None, tenant_id: str = "default",
                  limit: int = 20) -> list[Entity]:
    ents = get_graph_store().find_entities(name=name, entity_type=type, tenant_id=tenant_id, limit=limit)
    return [e for e in ents if not is_noise_entity(e.canonical_name)]


@router.get("/entities/{entity_id}", response_model=Entity | None)
def get_entity(entity_id: str) -> Entity | None:
    return get_graph_store().get_entity(entity_id)


@router.get("/neighborhood/{entity_id}")
def neighborhood(entity_id: str, depth: int = 1) -> dict:
    store = get_graph_store()
    if store.get_entity(entity_id) is None:
        raise HTTPException(status_code=404, detail="entity not found")
    sub = store.neighborhood(entity_id, depth=depth)
    ents, rels = _clean_subgraph(sub["entities"], sub["relations"])
    return {
        "entities": [e.model_dump() for e in ents],
        "relations": [r.model_dump() for r in rels],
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


@router.get("/communities/{community_id}/subgraph")
def community_subgraph(community_id: str, tenant_id: str = "default", depth: int = 4) -> dict:
    """Return the actual entities/relations behind a community summary for the SVG graph."""
    depth = max(1, min(depth, 8))
    summaries = build_community_summaries(tenant_id=tenant_id, limit=100, depth=depth)
    community = next((c for c in summaries if c.get("community_id") == community_id), None)
    if community is None:
        raise HTTPException(status_code=404, detail="community not found")

    entity_ids = set(community.get("entity_ids") or [])
    relation_ids = set(community.get("relation_ids") or [])
    sub = get_graph_store().traverse(list(entity_ids), max_hops=1)
    rels = [r for r in sub["relations"] if not relation_ids or r.relation_id in relation_ids]
    endpoint_ids = {eid for r in rels for eid in (r.subject_entity_id, r.object_entity_id)}
    ents = [e for e in sub["entities"] if e.entity_id in entity_ids or e.entity_id in endpoint_ids]
    ents, rels = _clean_subgraph(ents, rels)
    return {
        "community": community,
        "entities": [e.model_dump() for e in ents],
        "relations": [r.model_dump() for r in rels],
    }


@router.post("/search")
def search(req: QueryRequest) -> dict:
    """Question -> the entity multi-hop subgraph + the evidence chunks it routes to."""
    g = graph_for_query(req)
    ents, rels = _clean_subgraph(g["entities"], g["relations"])
    return {
        "entities": [e.model_dump() for e in ents],
        "relations": [r.model_dump() for r in rels],
        "evidence": [{"doc_id": c.doc_id, "page_number": c.page_number, "quote": c.text,
                      "bbox": c.bbox.model_dump() if c.bbox else None} for c in g["evidence"]],
        "community_summaries": [c for c in g.get("community_summaries", [])
                                if not is_noise_entity(_label_of(c))],
    }


def _label_of(c) -> str:
    return (c.get("label") if isinstance(c, dict) else getattr(c, "label", "")) or ""
