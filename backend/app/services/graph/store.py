"""Graph store behind a protocol. The graph is a ROUTER to evidence, never the source of truth:
- EVERY relation must carry source_refs with doc_id+page+quote, ENFORCED at upsert (reject otherwise).
- multi-hop traversal follows only whitelisted predicates and returns the EDGES (with their
  source_refs) so the answerer cites the underlying chunks, not graph facts.
- generation-versioned replace-on-reingest, same as chunks/facts.

InMemoryGraphStore is the offline reference (plain dicts; no networkx dep). Neo4jGraphStore is the
guarded drop-in (Cypher MERGE + payload-flip deactivation)."""
from __future__ import annotations

import json
from typing import Protocol, runtime_checkable

from app.logging_config import get_logger
from app.schemas.common import SourceRef
from app.schemas.entities import Entity
from app.schemas.relations import ALLOWED_PREDICATES, Relation

log = get_logger("graph")


class GraphIntegrityError(ValueError):
    """Raised when a relation is missing the evidence the TZ requires (no citation = no edge)."""


def validate_relation(rel: Relation) -> None:
    if not rel.source_refs:
        raise GraphIntegrityError(f"relation {rel.predicate.value} has no source_refs (no citation = no edge)")
    for sr in rel.source_refs:
        if not sr.doc_id or not sr.page_number or sr.bbox is None or not (sr.quote and sr.quote.strip()):
            raise GraphIntegrityError(
                f"relation {rel.predicate.value} source_ref missing doc_id/page/bbox/quote")


def verify_quote_grounded(rel: Relation, get_chunk_text) -> bool:
    """Substring check: each source_ref.quote must actually occur in its cited text (defense in
    depth). `get_chunk_text(doc_id, page) -> str | None`. Returns True if all refs ground."""
    for sr in rel.source_refs:
        text = get_chunk_text(sr.doc_id, sr.page_number)
        if text is None:
            continue
        if sr.quote.strip() not in text:
            return False
    return True


@runtime_checkable
class GraphStoreProtocol(Protocol):
    def upsert_entities(self, entities: list[Entity]) -> int: ...
    def upsert_relations(self, relations: list[Relation]) -> int: ...
    def deactivate_document_except(self, doc_id: str, keep_generation: str) -> int: ...
    def get_entity(self, entity_id: str): ...
    def find_entities(self, name: str | None = None, entity_type: str | None = None,
                      tenant_id: str = "default", limit: int = 20) -> list[Entity]: ...
    def neighborhood(self, entity_id: str, depth: int = 1) -> dict: ...
    def traverse(self, start_ids: list[str], predicates: set[str] | None = None,
                 max_hops: int = 2) -> dict: ...
    def counts(self) -> dict: ...


class _Node:
    __slots__ = ("entity", "active")

    def __init__(self, e: Entity):
        self.entity = e
        self.active = True


class _Edge:
    __slots__ = ("rel", "active")

    def __init__(self, r: Relation):
        self.rel = r
        self.active = True


class InMemoryGraphStore:
    name = "in-memory-graph"

    def __init__(self):
        self._nodes: dict[str, _Node] = {}
        self._edges: dict[str, _Edge] = {}

    def upsert_entities(self, entities: list[Entity]) -> int:
        for e in entities:
            self._nodes[e.entity_id] = _Node(e)
        return len(entities)

    def upsert_relations(self, relations: list[Relation]) -> int:
        for r in relations:
            validate_relation(r)   # ENFORCED — raises before anything is written
        for r in relations:
            self._edges[r.relation_id] = _Edge(r)
        return len(relations)

    def deactivate_document_except(self, doc_id: str, keep_generation: str) -> int:
        n = 0
        for coll in (self._nodes, self._edges):
            for item in coll.values():
                obj = item.entity if isinstance(item, _Node) else item.rel
                if obj.doc_id == doc_id and item.active and obj.generation_id != keep_generation:
                    item.active = False
                    n += 1
        return n

    def get_entity(self, entity_id: str):
        nd = self._nodes.get(entity_id)
        return nd.entity if nd and nd.active else None

    def find_entities(self, name=None, entity_type=None, tenant_id="default", limit=20) -> list[Entity]:
        n = (name or "").lower()
        out = []
        for nd in self._nodes.values():
            if not nd.active or nd.entity.tenant_id != tenant_id:
                continue
            e = nd.entity
            if entity_type and e.entity_type.value != entity_type:
                continue
            if n and n not in e.canonical_name.lower() and not any(n in a.lower() for a in e.aliases):
                continue
            out.append(e)
        out.sort(key=lambda e: (-e.confidence, e.entity_id))
        return out[:limit]

    def _active_edges(self) -> list[Relation]:
        return [ed.rel for ed in self._edges.values() if ed.active
                and self._is_active(ed.rel.subject_entity_id) and self._is_active(ed.rel.object_entity_id)]

    def _is_active(self, eid: str) -> bool:
        nd = self._nodes.get(eid)
        return bool(nd and nd.active)

    def traverse(self, start_ids, predicates=None, max_hops=2) -> dict:
        allowed = (predicates or ALLOWED_PREDICATES) & ALLOWED_PREDICATES
        edges = self._active_edges()
        adj: dict[str, list[Relation]] = {}
        for r in edges:
            adj.setdefault(r.subject_entity_id, []).append(r)
            adj.setdefault(r.object_entity_id, []).append(r)
        seen_nodes: set[str] = set(start_ids)
        used_edges: dict[str, Relation] = {}
        frontier = list(start_ids)
        for _ in range(max_hops):
            nxt: list[str] = []
            for nid in frontier:
                for r in adj.get(nid, []):
                    if r.predicate.value not in allowed:
                        continue
                    used_edges[r.relation_id] = r
                    other = r.object_entity_id if r.subject_entity_id == nid else r.subject_entity_id
                    if other not in seen_nodes:
                        seen_nodes.add(other)
                        nxt.append(other)
            frontier = nxt
            if not frontier:
                break
        return {
            "entities": [self._nodes[i].entity for i in seen_nodes if i in self._nodes and self._nodes[i].active],
            "relations": list(used_edges.values()),
        }

    def neighborhood(self, entity_id: str, depth: int = 1) -> dict:
        if not self._is_active(entity_id):
            return {"entities": [], "relations": []}
        return self.traverse([entity_id], max_hops=depth)

    def counts(self) -> dict:
        return {"entities": sum(1 for n in self._nodes.values() if n.active),
                "relations": sum(1 for e in self._edges.values() if e.active)}


class Neo4jGraphStore:  # pragma: no cover - needs neo4j driver + a running server (verify live)
    name = "neo4j-graph"

    # MERGE keys must be unique or re-ingest silently duplicates nodes/edges.
    _CONSTRAINTS = (
        "CREATE CONSTRAINT entity_id_unique IF NOT EXISTS "
        "FOR (n:Entity) REQUIRE n.entity_id IS UNIQUE",
        # relationship property uniqueness needs Neo4j >= 5.7 — warn-and-continue if older
        "CREATE CONSTRAINT relation_id_unique IF NOT EXISTS "
        "FOR ()-[r:REL]-() REQUIRE r.relation_id IS UNIQUE",
    )

    def __init__(self, uri: str, auth: tuple[str, str]):
        try:
            from neo4j import GraphDatabase  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "GRAPH_BACKEND=neo4j requires the 'stores' extra (uv sync --extra stores), "
                "or set GRAPH_BACKEND=memory.") from exc
        self._driver = GraphDatabase.driver(uri, auth=auth)
        try:
            self._driver.verify_connectivity()
        except Exception as exc:
            self._driver.close()
            raise RuntimeError(
                f"GRAPH_BACKEND=neo4j but Neo4j at {uri} is unavailable: {exc}. Start it "
                "(docker compose --profile remote up -d neo4j) or set GRAPH_BACKEND=memory."
            ) from exc
        self._ensure_constraints()

    def _ensure_constraints(self) -> None:
        with self._driver.session() as s:
            for stmt in self._CONSTRAINTS:
                try:
                    s.run(stmt).consume()
                except Exception as exc:  # noqa: BLE001 — old servers lack rel-constraints
                    log.warning("neo4j_constraint_skipped", statement=stmt, error=str(exc))

    def close(self) -> None:
        self._driver.close()

    def upsert_entities(self, entities: list[Entity]) -> int:
        with self._driver.session() as s:
            for e in entities:
                s.run("MERGE (n:Entity {entity_id:$id}) SET n += $props",
                      id=e.entity_id, props={"canonical_name": e.canonical_name,
                                             "entity_type": e.entity_type.value, "doc_id": e.doc_id,
                                             "tenant_id": e.tenant_id, "generation_id": e.generation_id,
                                             "aliases": list(e.aliases), "confidence": e.confidence,
                                             "source_refs": [sr.model_dump_json() for sr in e.source_refs],
                                             "is_active": True})
        return len(entities)

    @staticmethod
    def _to_entity(n) -> Entity:
        return Entity(entity_id=n["entity_id"], canonical_name=n.get("canonical_name", ""),
                      entity_type=n.get("entity_type", "unknown"), aliases=list(n.get("aliases", [])),
                      doc_id=n.get("doc_id", ""), tenant_id=n.get("tenant_id", "default"),
                      source_refs=[SourceRef.model_validate_json(x) for x in n.get("source_refs", [])],
                      confidence=n.get("confidence", 0.0), generation_id=n.get("generation_id", ""))

    @staticmethod
    def _to_relation(e) -> Relation:
        return Relation(relation_id=e["relation_id"], subject_entity_id=e.get("subject_entity_id", ""),
                        predicate=e.get("predicate", "MENTIONS"), object_entity_id=e.get("object_entity_id", ""),
                        qualifiers=json.loads(e.get("qualifiers_json", "{}")), doc_id=e.get("doc_id", ""),
                        tenant_id=e.get("tenant_id", "default"),
                        source_refs=[SourceRef.model_validate_json(x) for x in e.get("source_refs", [])],
                        confidence=e.get("confidence", 0.0), extraction_method=e.get("extraction_method", "rule"),
                        generation_id=e.get("generation_id", ""))

    def get_entity(self, entity_id: str):
        with self._driver.session() as s:
            rec = s.run("MATCH (n:Entity {entity_id:$id}) WHERE n.is_active RETURN n", id=entity_id).single()
            return self._to_entity(rec["n"]) if rec else None

    def find_entities(self, name=None, entity_type=None, tenant_id="default", limit=20) -> list[Entity]:
        where = ["n.is_active", "n.tenant_id=$t"]
        if entity_type:
            where.append("n.entity_type=$et")
        if name:
            where.append("(toLower(n.canonical_name) CONTAINS toLower($nm) "
                         "OR any(a IN n.aliases WHERE toLower(a) CONTAINS toLower($nm)))")
        q = f"MATCH (n:Entity) WHERE {' AND '.join(where)} RETURN n LIMIT $lim"
        with self._driver.session() as s:
            recs = s.run(q, t=tenant_id, et=entity_type, nm=name, lim=limit)
            return [self._to_entity(r["n"]) for r in recs]

    def traverse(self, start_ids, predicates=None, max_hops=2) -> dict:
        allowed = list((predicates or ALLOWED_PREDICATES) & ALLOWED_PREDICATES)
        hops = max(1, int(max_hops))
        ents: dict[str, Entity] = {}
        rels: dict[str, Relation] = {}
        with self._driver.session() as s:
            recs = s.run(
                f"MATCH (s:Entity) WHERE s.entity_id IN $ids "
                f"MATCH p=(s)-[r:REL*1..{hops}]-(o:Entity) "
                f"WHERE all(e IN relationships(p) WHERE e.is_active AND e.predicate IN $preds) "
                f"  AND all(n IN nodes(p) WHERE n.is_active) "
                f"RETURN nodes(p) AS ns, relationships(p) AS rs",
                ids=list(start_ids), preds=allowed)
            for rec in recs:
                for n in rec["ns"]:
                    ents[n["entity_id"]] = self._to_entity(n)
                for e in rec["rs"]:
                    rels[e["relation_id"]] = self._to_relation(e)
        for sid in start_ids:
            e = self.get_entity(sid)
            if e:
                ents.setdefault(sid, e)
        return {"entities": list(ents.values()), "relations": list(rels.values())}

    def neighborhood(self, entity_id: str, depth: int = 1) -> dict:
        if self.get_entity(entity_id) is None:
            return {"entities": [], "relations": []}
        return self.traverse([entity_id], max_hops=depth)

    def counts(self) -> dict:
        with self._driver.session() as s:
            ne = s.run("MATCH (n:Entity) WHERE n.is_active RETURN count(n) AS c").single()["c"]
            nr = s.run("MATCH ()-[e:REL]->() WHERE e.is_active RETURN count(e) AS c").single()["c"]
        return {"entities": ne, "relations": nr}

    def upsert_relations(self, relations: list[Relation]) -> int:
        for r in relations:
            validate_relation(r)   # ENFORCED before any write
        with self._driver.session() as s:
            for r in relations:
                s.run("MATCH (a:Entity {entity_id:$s}),(b:Entity {entity_id:$o}) "
                      "MERGE (a)-[e:REL {relation_id:$rid}]->(b) SET e += $props",
                      s=r.subject_entity_id, o=r.object_entity_id, rid=r.relation_id,
                      props={"predicate": r.predicate.value, "subject_entity_id": r.subject_entity_id,
                             "object_entity_id": r.object_entity_id, "qualifiers_json": json.dumps(r.qualifiers),
                             "doc_id": r.doc_id, "tenant_id": r.tenant_id, "generation_id": r.generation_id,
                             "confidence": r.confidence, "extraction_method": r.extraction_method,
                             "is_active": True,
                             "source_refs": [sr.model_dump_json() for sr in r.source_refs]})
        return len(relations)

    def deactivate_document_except(self, doc_id, keep_generation) -> int:
        n = 0
        with self._driver.session() as s:
            n += s.run("MATCH (x:Entity) WHERE x.doc_id=$d AND x.generation_id<>$g "
                       "SET x.is_active=false RETURN count(x) AS c", d=doc_id, g=keep_generation).single()["c"]
            n += s.run("MATCH ()-[e:REL]->() WHERE e.doc_id=$d AND e.generation_id<>$g "
                       "SET e.is_active=false RETURN count(e) AS c", d=doc_id, g=keep_generation).single()["c"]
        return n


_store: GraphStoreProtocol | None = None


def get_graph_store() -> GraphStoreProtocol:
    global _store
    if _store is None:
        from app.settings import get_settings
        s = get_settings()
        if s.graph_backend == "neo4j":
            user, _, pw = (s.neo4j_auth or "neo4j/neo4j").partition("/")
            _store = Neo4jGraphStore(s.neo4j_uri or "bolt://localhost:7687", (user, pw))
        else:
            _store = InMemoryGraphStore()
    return _store


def reset_graph_store() -> None:
    global _store
    _store = None


def close_graph_store() -> None:
    """App shutdown: close backend drivers (Neo4j), then drop the singleton."""
    global _store
    if _store is not None and hasattr(_store, "close"):
        _store.close()
    _store = None
