"""Evidence-backed graph community summaries.

This is deliberately deterministic: summaries are derived from active graph entities/relations
that already passed the "no source_refs/bbox/quote = no edge" contract. The summary helps UI and
query planning, but it never becomes an uncited source of truth; answers still cite edge evidence
chunks/pages.
"""
from __future__ import annotations

import hashlib
from collections import Counter

from app.schemas.entities import Entity
from app.schemas.relations import Relation
from app.services.graph.store import get_graph_store

_TYPE_LABELS = {
    "field": "месторождение",
    "well": "скважины",
    "formation": "пласты",
    "suite": "свиты",
    "horizon": "горизонты",
    "parameter": "параметры",
    "method": "исследования",
    "location": "локации",
    "concept": "понятия",
}

_PREDICATE_LABELS = {
    "FIELD_CONTAINS_WELL": "содержит скважину",
    "WELL_INTERSECTS_FORMATION": "вскрывает пласт",
    "FORMATION_PART_OF_SUITE": "входит в свиту",
    "HAS_PARAMETER": "имеет параметр",
    "LOCATED_IN": "расположено в",
    "STUDIED_BY": "изучалось методом",
    "CORE_STUDY_PERFORMED": "подтверждено керновыми исследованиями",
    "MENTIONS": "упоминается вместе с",
}

_ANCHOR_PRIORITY = {
    "field": 0,
    "suite": 1,
    "formation": 2,
    "well": 3,
    "parameter": 4,
    "method": 5,
    "location": 6,
    "concept": 7,
}


def _community_id(relations: list[Relation], entities: list[Entity]) -> str:
    basis = "|".join(sorted(r.relation_id for r in relations)) or "|".join(
        sorted(e.entity_id for e in entities)
    )
    return "comm_" + hashlib.blake2b(basis.encode("utf-8"), digest_size=8).hexdigest()


def _anchor(entities: list[Entity], degree: Counter[str]) -> Entity | None:
    if not entities:
        return None
    return sorted(
        entities,
        key=lambda e: (
            _ANCHOR_PRIORITY.get(e.entity_type.value, 99),
            -degree.get(e.entity_id, 0),
            -e.confidence,
            e.canonical_name,
        ),
    )[0]


def _relation_phrase(rel: Relation, by_id: dict[str, Entity]) -> str:
    subj = by_id.get(rel.subject_entity_id)
    obj = by_id.get(rel.object_entity_id)
    left = subj.canonical_name if subj else rel.subject_entity_id
    right = obj.canonical_name if obj else rel.object_entity_id
    pred = _PREDICATE_LABELS.get(rel.predicate.value, rel.predicate.value)
    value = rel.qualifiers.get("raw_value") or rel.qualifiers.get("value")
    unit = rel.qualifiers.get("unit")
    suffix = f" ({value}{(' ' + unit) if unit else ''})" if value else ""
    return f"{left} - {pred} - {right}{suffix}"


def summarize_subgraph(entities: list[Entity], relations: list[Relation],
                       max_relations: int = 6, max_evidence: int = 8) -> dict | None:
    """Build one compact, source-backed summary for an already selected subgraph."""
    evidence = []
    for rel in relations:
        for sr in rel.source_refs:
            if not (sr.doc_id and sr.page_number and sr.bbox is not None and sr.quote):
                continue
            evidence.append({
                "relation_id": rel.relation_id,
                "doc_id": sr.doc_id,
                "page_number": sr.page_number,
                "bbox": sr.bbox.model_dump(),
                "quote": sr.quote,
            })
            if len(evidence) >= max_evidence:
                break
        if len(evidence) >= max_evidence:
            break
    if not evidence:
        return None

    by_id = {e.entity_id: e for e in entities}
    degree: Counter[str] = Counter()
    for rel in relations:
        degree[rel.subject_entity_id] += 1
        degree[rel.object_entity_id] += 1
    anchor = _anchor(entities, degree)
    type_counts = Counter(e.entity_type.value for e in entities)
    type_text = ", ".join(
        f"{_TYPE_LABELS.get(t, t)}: {n}" for t, n in sorted(type_counts.items())
    )
    top_relations = sorted(
        relations,
        key=lambda r: (-len(r.source_refs), -r.confidence, r.predicate.value, r.relation_id),
    )[:max_relations]
    relation_text = "; ".join(_relation_phrase(r, by_id) for r in top_relations)
    label = anchor.canonical_name if anchor else "графовое сообщество"
    summary = (
        f"Сообщество вокруг «{label}»: {len(entities)} сущн., {len(relations)} связей"
        f" ({type_text}). Ключевые связи: {relation_text}."
    )
    return {
        "community_id": _community_id(relations, entities),
        "label": label,
        "method": "deterministic_evidence_backed_v1",
        "summary": summary,
        "entity_count": len(entities),
        "relation_count": len(relations),
        "entity_type_counts": dict(type_counts),
        "entity_ids": sorted(e.entity_id for e in entities),
        "relation_ids": sorted(r.relation_id for r in relations),
        "evidence": evidence,
    }


def build_community_summaries(tenant_id: str = "default", limit: int = 20,
                              depth: int = 4, entity_scan_limit: int = 10000) -> list[dict]:
    """Summarize active connected components/ego communities.

    The store API intentionally exposes no arbitrary graph query. We scan active entities, expand
    one hop at a time through the store's whitelisted traversal, and mark reached nodes as seen.
    That keeps Neo4j and memory behavior aligned and avoids unbounded Cypher in the API layer.
    """
    store = get_graph_store()
    seeds = store.find_entities(tenant_id=tenant_id, limit=entity_scan_limit)
    seen: set[str] = set()
    summaries: list[dict] = []
    for seed in sorted(seeds, key=lambda e: (e.entity_type.value, e.canonical_name, e.entity_id)):
        if seed.entity_id in seen:
            continue
        frontier = {seed.entity_id}
        entities: dict[str, Entity] = {seed.entity_id: seed}
        relations: dict[str, Relation] = {}
        for _ in range(max(1, depth)):
            sub = store.traverse(list(frontier), max_hops=1)
            next_frontier: set[str] = set()
            for ent in sub["entities"]:
                entities[ent.entity_id] = ent
                if ent.entity_id not in seen and ent.entity_id not in frontier:
                    next_frontier.add(ent.entity_id)
            for rel in sub["relations"]:
                relations[rel.relation_id] = rel
                for eid in (rel.subject_entity_id, rel.object_entity_id):
                    if eid not in seen and eid not in frontier:
                        next_frontier.add(eid)
            if not next_frontier:
                break
            frontier = next_frontier

        seen.update(entities)
        summary = summarize_subgraph(list(entities.values()), list(relations.values()))
        if summary is not None:
            summaries.append(summary)

    summaries.sort(key=lambda s: (-s["relation_count"], -s["entity_count"], s["label"]))
    return summaries[:limit]
