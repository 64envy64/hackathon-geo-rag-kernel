"""Graph-lite: deterministic normalization, ENFORCED source_refs (no citation = no edge),
generation replace-on-reingest, multi-hop-as-router (returns evidence, not graph facts)."""
from __future__ import annotations

import pytest

from app.schemas.common import BBox, SourceRef
from app.schemas.entities import Entity, EntityType
from app.schemas.parsed import Block, BlockType, ParsedPage
from app.schemas.query import QueryRequest
from app.schemas.relations import Predicate, Relation
from app.services.graph.extract import extract_graph
from app.services.graph.community import build_community_summaries, summarize_subgraph
from app.services.graph.normalize import canonicalize
from app.services.graph.store import GraphIntegrityError, InMemoryGraphStore, validate_relation
from app.services.parsing.parsed_adapter import build_parsed_document


def _doc(text: str, doc_id: str = "docG"):
    b = Block(block_id="b0", page_id="p", page_number=42, type=BlockType.paragraph, text=text,
              bbox=BBox(x0=1, y0=2, x1=3, y1=4), confidence=0.9, reading_order=0)
    return build_parsed_document(doc_id, [ParsedPage(page_id="p", doc_id=doc_id, page_number=42,
                                                     width=100, height=100, blocks=[b])])


def test_normalization_canonical_forms():
    assert canonicalize("скв. № 247", "well") == "скважина 247"
    assert canonicalize("Ю₁³", "formation") == "Ю1-3"
    assert canonicalize("пласт БС-10", "formation") == "БС10"
    assert canonicalize("баженовской свиты", "suite") == "баженовская свита"


def test_relation_without_source_refs_is_rejected():
    bad = Relation(relation_id="r", subject_entity_id="a", predicate=Predicate.has_parameter,
                   object_entity_id="b", doc_id="d", source_refs=[])
    with pytest.raises(GraphIntegrityError):
        validate_relation(bad)
    with pytest.raises(GraphIntegrityError):
        InMemoryGraphStore().upsert_relations([bad])
    # a source_ref missing a quote is also rejected
    bad2 = bad.model_copy(update={"source_refs": [SourceRef(doc_id="d", page_number=1, quote="")]})
    with pytest.raises(GraphIntegrityError):
        validate_relation(bad2)
    # exact-region citation is part of the graph contract: doc/page/quote without bbox is not enough
    bad3 = bad.model_copy(update={
        "source_refs": [SourceRef(doc_id="d", page_number=1, quote="пласт БС10", bbox=None)],
    })
    with pytest.raises(GraphIntegrityError):
        validate_relation(bad3)


def test_extract_builds_grounded_edges():
    parsed = _doc("В скважине 247 пласт БС10 вскрыт; нефтенасыщенность пласта БС10 составляет 0,72.")
    ents, rels = extract_graph(parsed, generation_id="g1")
    assert rels, "no relations extracted"
    # every edge carries source_refs with a quote that is a substring of the block text (groundable)
    block_text = parsed.pages[0].blocks[0].text
    for r in rels:
        assert r.source_refs and all(sr.quote in block_text for sr in r.source_refs)
        assert r.source_refs[0].bbox is not None and r.source_refs[0].page_number == 42
    preds = {r.predicate for r in rels}
    assert Predicate.well_intersects_formation in preds          # скв.247 <-> пласт БС10
    assert Predicate.has_parameter in preds                       # БС10 -> нефтенасыщенность=0.72
    # canonical merge: скважина 247 and пласт БС10 are single nodes
    names = {e.canonical_name for e in ents}
    assert "скважина 247" in names and "БС10" in names


def test_llm_structured_extraction_adds_grounded_edge(monkeypatch):
    import app.services.gateway as gw_mod
    import app.services.graph.extract as gx

    class Settings:
        graph_extraction_mode = "hybrid"
        graph_llm_max_blocks = 3

    class Result:
        obj = {
            "entities": [
                {"name": "скважине 247", "type": "well"},
                {"name": "керновые исследования", "type": "method"},
            ],
            "relations": [
                {
                    "subject": "скважине 247",
                    "subject_type": "well",
                    "predicate": "CORE_STUDY_PERFORMED",
                    "object": "керновые исследования",
                    "object_type": "method",
                    "quote": "В скважине 247 выполнены керновые исследования",
                },
            ],
        }

    class Gateway:
        def chat(self, req):
            assert req.task == "extract"
            assert req.require_structured_outputs is True
            return Result(), object()

    monkeypatch.setattr(gx, "get_settings", lambda: Settings())
    monkeypatch.setattr(gw_mod, "get_gateway", lambda: Gateway())

    ents, rels = extract_graph(
        _doc("В скважине 247 выполнены керновые исследования баженовской свиты."),
        generation_id="g1",
    )

    assert any(r.predicate == Predicate.core_study_performed and r.extraction_method == "llm" for r in rels)
    edge = next(r for r in rels if r.predicate == Predicate.core_study_performed
                and r.extraction_method == "llm")
    assert edge.source_refs[0].bbox is not None
    assert edge.source_refs[0].quote == "В скважине 247 выполнены керновые исследования"
    assert {e.entity_type for e in ents} >= {EntityType.well, EntityType.method}


def test_graph_replace_on_reingest():
    store = InMemoryGraphStore()
    for gen, text in [("g1", "В скважине 247 пласт БС10."), ("g2", "В скважине 248 пласт БС11.")]:
        ents, rels = extract_graph(_doc(text), generation_id=gen)
        store.upsert_entities(ents)
        store.upsert_relations(rels)
        store.deactivate_document_except("docG", gen)
    # only the latest generation is active
    active_wells = {e.canonical_name for e in store.find_entities(entity_type="well")}
    assert active_wells == {"скважина 248"}


def test_multihop_returns_evidence_not_graph_facts():
    from app.services.graph.store import get_graph_store
    from app.services.retrieval.graph_retriever import graph_for_query
    parsed = _doc("В скважине 247 вскрыт пласт БС10; по пласту БС10 проведены исследования.")
    ents, rels = extract_graph(parsed, generation_id="g1")
    gs = get_graph_store()
    gs.upsert_entities(ents)
    gs.upsert_relations(rels)
    out = graph_for_query(QueryRequest(question="что известно про пласт БС10 и скважину 247?"))
    assert out["relations"], "traversal found no edges"
    assert out["evidence"], "graph produced no evidence chunks"
    ev = out["evidence"][0]
    # evidence is a CITABLE chunk (page+bbox+quote), not a graph fact
    assert ev.source == "graph" and ev.bbox is not None and ev.page_number == 42
    assert ev.text and ev.text in parsed.pages[0].blocks[0].text
    assert out["community_summaries"], "graph search should surface evidence-backed community summaries"
    summary = out["community_summaries"][0]
    assert summary["method"] == "deterministic_evidence_backed_v1"
    assert summary["evidence"] and summary["evidence"][0]["bbox"] is not None
    assert "скважина 247" in summary["summary"]


def test_suite_well_core_study_block_routes_multihop():
    from app.services.graph.store import get_graph_store
    from app.services.retrieval.graph_retriever import graph_for_query

    text = (
        "Отложения баженовской свиты изучались на Пальяновской площади. "
        "Однако два года назад была пробурена скв. 153. "
        "В рамках выполнения петрофизических исследований была определена пористость "
        "образцов керна и изучена проницаемость."
    )
    parsed = _doc(text)
    ents, rels = extract_graph(parsed, generation_id="g1")
    gs = get_graph_store()
    gs.upsert_entities(ents)
    gs.upsert_relations(rels)

    out = graph_for_query(QueryRequest(
        question="В каких скважинах, вскрывших баженовскую свиту, проводились исследования керна?"
    ))

    assert any(r.predicate == Predicate.mentions for r in out["relations"])
    assert any(r.predicate == Predicate.core_study_performed for r in out["relations"])
    assert out["evidence"]
    assert any("скв. 153" in ev.text for ev in out["evidence"])


def test_ingest_does_not_crash_on_bbox_less_block():  # robustness: bbox required on edges, but ingest degrades
    from app.services.graph.store import get_graph_store
    from app.services.indexing.build import index_parsed_document
    b = Block(block_id="b0", page_id="p", page_number=1, type=BlockType.paragraph,
              text="В скважине 247 вскрыт пласт БС10.", bbox=None, reading_order=0)
    doc = build_parsed_document("docNB", [ParsedPage(page_id="p", doc_id="docNB", page_number=1,
                                                     width=100, height=100, blocks=[b])])
    index_parsed_document(doc)                          # must NOT raise GraphIntegrityError
    # bbox-less edges are dropped (no exact region = no edge), entities may still exist
    rels = [r for r in get_graph_store()._edges.values()] if hasattr(get_graph_store(), "_edges") else []
    assert all(r.rel.source_refs[0].bbox is not None for r in rels if r.active)


def test_well_formation_clause_attributes_param_to_formation_not_well():  # P2
    from app.services.facts.extract import extract_facts
    facts = extract_facts(_doc("Пористость пласта БС10 в скважине 247 равна 18 %."), generation_id="g1")
    f = next(f for f in facts if f.parameter == "пористость")
    assert f.value == "18"                  # NOT 247 (the well id is masked before the value search)
    assert "БС10" in f.entity and "247" not in f.entity   # attributed to the nearest entity (formation)


def test_verify_quote_grounded_rejects_fabricated_quote():  # P3 — defense-in-depth is wired
    from app.services.graph.store import verify_quote_grounded
    real = Relation(relation_id="r1", subject_entity_id="a", predicate=Predicate.has_parameter,
                    object_entity_id="b", doc_id="d", source_refs=[SourceRef(doc_id="d", page_number=1, quote="пласт БС10")])
    fake = real.model_copy(update={"relation_id": "r2",
                                   "source_refs": [SourceRef(doc_id="d", page_number=1, quote="выдуманная цитата")]})
    lut = lambda doc, page: "в скважине 247 вскрыт пласт БС10"  # noqa: E731
    assert verify_quote_grounded(real, lut) is True
    assert verify_quote_grounded(fake, lut) is False


def test_exact_entity_routing_does_not_match_digit_prefix():  # P3
    import app.services.graph.store as gs_mod
    from app.services.retrieval.graph_retriever import graph_for_query
    store = InMemoryGraphStore()
    # well 2470 exists with an edge; a question about well 247 must NOT route to it
    ents, rels = extract_graph(_doc("В скважине 2470 вскрыт пласт БС10."), generation_id="g1")
    store.upsert_entities(ents)
    store.upsert_relations(rels)
    gs_mod._store = store
    assert graph_for_query(QueryRequest(question="скважина 247?"))["evidence"] == []


def test_neo4j_store_satisfies_full_protocol():  # P1 — drop-in must be complete
    from app.services.graph.store import GraphStoreProtocol, InMemoryGraphStore, Neo4jGraphStore
    assert isinstance(InMemoryGraphStore(), GraphStoreProtocol)
    for m in ("upsert_entities", "upsert_relations", "deactivate_document_except",
              "get_entity", "find_entities", "neighborhood", "traverse", "counts"):
        assert callable(getattr(Neo4jGraphStore, m, None)), f"Neo4j missing {m}"


def test_neo4j_find_entities_parenthesizes_alias_or():  # P2: OR must not bypass tenant/type/active
    from app.services.graph.store import Neo4jGraphStore

    class Result:
        def __iter__(self):
            return iter(())

    class Session:
        query = ""

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def run(self, q, **_kwargs):
            self.__class__.query = q
            return Result()

    class Driver:
        def session(self):
            return Session()

    store = object.__new__(Neo4jGraphStore)
    store._driver = Driver()
    assert store.find_entities(name="БС10", entity_type="formation", tenant_id="t1") == []
    assert "AND (toLower(n.canonical_name)" in Session.query
    assert "aliases WHERE" in Session.query
    assert ") RETURN n" in Session.query


def test_entity_node_only_no_overlapping_edge_yields_no_evidence():
    # a question entity that exists but has no traversable edge -> no evidence (graph never invents)
    store = InMemoryGraphStore()
    store.upsert_entities([Entity(entity_id="ent_x", canonical_name="скважина 999",
                                  entity_type=EntityType.well, doc_id="docG", generation_id="g1")])
    from app.services.retrieval.graph_retriever import graph_for_query
    import app.services.graph.store as gs_mod
    gs_mod._store = store
    out = graph_for_query(QueryRequest(question="скважина 999?"))
    assert out["evidence"] == []


def test_community_summary_is_source_backed():
    parsed = _doc("В скважине 247 вскрыт пласт БС10; по пласту БС10 проведены исследования.")
    ents, rels = extract_graph(parsed, generation_id="g1")
    summary = summarize_subgraph(ents, rels)

    assert summary is not None
    assert summary["community_id"].startswith("comm_")
    assert summary["relation_count"] == len(rels)
    assert all(ev["quote"] in parsed.pages[0].blocks[0].text for ev in summary["evidence"])
    assert all(ev["bbox"] is not None for ev in summary["evidence"])


def test_build_community_summaries_scans_store_components():
    import app.services.graph.store as gs_mod

    store = InMemoryGraphStore()
    ents, rels = extract_graph(_doc("В скважине 247 вскрыт пласт БС10."), generation_id="g1")
    store.upsert_entities(ents)
    store.upsert_relations(rels)
    gs_mod._store = store

    summaries = build_community_summaries()
    assert len(summaries) == 1
    assert summaries[0]["evidence"]
    assert summaries[0]["entity_count"] >= 2
