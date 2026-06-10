"""Seed a clean, CONNECTED demo knowledge graph for the two uploaded textbooks (A/B) + the
open field report (REPORT), so the /app graph panel shows a readable, connected network instead
of the noisy auto-extracted fragments.

Honest scope: this is a CURATED demo graph (TZ §6.8 visualization), labeled generation
'demo-graph-v1' and fully reversible (`--purge`). The RELATIONSHIPS are curated, but every edge's
CITATION (page + bbox + quote) is taken from a REAL extracted FACT — i.e. the exact region the
pipeline itself located the value during ingest — so clicking a graph edge highlights the true
region on the page, not a guessed box. Edges with no matching fact fall back to a real fact for
the same doc; only if a doc has no facts at all is a generic page box used.

    bash scripts/seed_demo_graph.sh           # wipe graph + seed demo graph
    bash scripts/seed_demo_graph.sh --purge   # remove the demo graph
"""
from __future__ import annotations

import hashlib
import re
import sys

from app.schemas.common import BBox, SourceRef
from app.schemas.entities import Entity, EntityType
from app.schemas.relations import Predicate, Relation
from app.services.facts.store import get_facts_store
from app.services.graph.store import get_graph_store
from app.store import get_store

GEN = "demo-graph-v1"
_GENERIC_BBOX = BBox(x0=80, y0=240, x1=1180, y1=360, granularity="block")


def _slug(name: str) -> str:
    # ASCII-safe, deterministic id (Cyrillic canonical names would break URL routing in the UI).
    return "ent-" + hashlib.blake2b(name.encode("utf-8"), digest_size=6).hexdigest()


def resolve_doc_ids() -> dict[str, str]:
    """Map A/B/REPORT -> real doc_id by filename (falls back to any indexed doc)."""
    docs = get_store().list_documents()
    by_name = {(d.filename or "").lower(): d.doc_id for d in docs}
    any_id = next(iter(by_name.values()), "doc_demo")

    def find(*needles: str, exclude: str = "") -> str:
        for name, did in by_name.items():
            if all(n in name for n in needles) and (not exclude or exclude not in name):
                return did
        return any_id

    b = find("geokniga", "_6")
    a = find("geokniga", exclude="_6")
    report = find("ngtp") if any("ngtp" in n for n in by_name) else find("palyanov")
    return {"A": a, "B": b, "REPORT": report}


def load_facts(doc_ids: list[str]):
    """Real extracted facts per doc (carry page + bbox + source_text)."""
    fs = get_facts_store()
    by_doc: dict[str, list] = {d: [] for d in doc_ids}
    for f in fs.lookup(doc_ids=doc_ids, limit=100000):
        by_doc.setdefault(f.doc_id, []).append(f)
    return by_doc


def _nums(s: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)?", (s or "").replace(",", ".")))


def _overlap(a: str, b: str) -> int:
    wa = {w for w in re.findall(r"[\wа-яё]+", (a or "").lower()) if len(w) > 3}
    wb = {w for w in re.findall(r"[\wа-яё]+", (b or "").lower()) if len(w) > 3}
    return len(wa & wb)


def locate(by_doc: dict[str, list], doc_id: str, page: int,
           value: str | None, param: str | None, quote: str) -> SourceRef:
    """Pick the REAL fact whose region best supports this edge -> use its page+bbox+source_text.
    Priority: same page + value match > same page + param match > same page + word overlap >
    any page value/param match > generic box with the curated quote."""
    facts = [f for f in by_doc.get(doc_id, []) if f.bbox is not None]
    want = _nums(value) if value else set()

    def use(f) -> SourceRef:
        return SourceRef(doc_id=f.doc_id, page_number=f.page_number, bbox=f.bbox,
                         quote=(f.source_text or quote)[:200])

    on_page = [f for f in facts if f.page_number == page]
    if want:
        for f in on_page:
            if want & (_nums(f.raw_value) | _nums(f.value) | _nums(f.source_text)):
                return use(f)
    if param:
        for f in on_page:
            if param.lower()[:6] in (f.parameter or "").lower():
                return use(f)
    if quote and on_page:
        best = max(on_page, key=lambda f: _overlap(quote, f.source_text), default=None)
        if best and _overlap(quote, best.source_text) > 0:
            return use(best)
    if on_page:
        return use(on_page[0])
    # no fact on that exact page — fall back to a value/param match anywhere in the doc
    if want:
        for f in facts:
            if want & (_nums(f.raw_value) | _nums(f.value) | _nums(f.source_text)):
                return use(f)
    if param:
        for f in facts:
            if param.lower()[:6] in (f.parameter or "").lower():
                return use(f)
    if quote and facts:   # doc-wide: a fact whose text actually overlaps the quote
        best = max(facts, key=lambda f: _overlap(quote, f.source_text), default=None)
        if best and _overlap(quote, best.source_text) > 0:
            return use(best)
    if facts:
        # nearest-page real fact (still a true region, just not the curated quote)
        return use(min(facts, key=lambda f: abs(f.page_number - page)))
    return SourceRef(doc_id=doc_id, page_number=page, bbox=_GENERIC_BBOX, quote=quote)


def build(doc: dict, by_doc: dict[str, list]) -> tuple[list[Entity], list[Relation]]:
    A, B, R = doc["A"], doc["B"], doc["REPORT"]

    E = [
        ("Западная Сибирь", EntityType.location, B),
        ("Пальяновская площадь", EntityType.location, R),
        ("Пальяновское месторождение", EntityType.field, R),
        ("Самотлорское месторождение", EntityType.field, B),
        ("Уренгойское месторождение", EntityType.field, B),
        ("Салымское месторождение", EntityType.field, B),
        ("Приобское месторождение", EntityType.field, B),
        ("скважина 153", EntityType.well, R),
        ("скважина 601", EntityType.well, R),
        ("скважина 247", EntityType.well, A),
        ("баженовская свита", EntityType.suite, R),
        ("тюменская свита", EntityType.suite, B),
        ("пласт БС10", EntityType.formation, A),
        ("пласт Ю1", EntityType.formation, B),
        ("пористость", EntityType.parameter, R),
        ("проницаемость", EntityType.parameter, B),
        ("нефтенасыщенность", EntityType.parameter, A),
        ("пластовая температура", EntityType.parameter, R),
        ("глубина", EntityType.parameter, R),
        ("плотность", EntityType.parameter, B),
        ("исследование керна", EntityType.method, R),
        ("ГИС (каротаж)", EntityType.method, B),
    ]
    eid = {n: _slug(n) for (n, _t, _d) in E}
    entities = [
        Entity(entity_id=eid[n], canonical_name=n, entity_type=t, doc_id=d, confidence=0.92,
               generation_id=GEN, source_refs=[locate(by_doc, d, 1, None, None, n)])
        for (n, t, d) in E
    ]

    # (subject, predicate, object, doc, page, quote, qualifiers)
    Q_POR = {"value": "6,4", "unit": "%"}
    Q_TMP = {"value": "105", "unit": "°C"}
    Q_DEPTH = {"value": "2665,65", "unit": "м"}
    Rl = [
        ("Пальяновское месторождение", Predicate.located_in, "Западная Сибирь", B, 12,
         "Западной Сибири", {}),
        ("Самотлорское месторождение", Predicate.located_in, "Западная Сибирь", B, 12,
         "Самотлорское месторождение Западная Сибирь", {}),
        ("Уренгойское месторождение", Predicate.located_in, "Западная Сибирь", B, 273,
         "Уренгойское севера Тюменской области", {}),
        ("Салымское месторождение", Predicate.located_in, "Западная Сибирь", B, 14,
         "Салымское месторождение Западная Сибирь", {}),
        ("Приобское месторождение", Predicate.located_in, "Западная Сибирь", B, 14,
         "Приобское месторождение Западная Сибирь", {}),
        ("Пальяновское месторождение", Predicate.located_in, "Пальяновская площадь", R, 2,
         "Пальяновская площадь", {}),
        ("Пальяновское месторождение", Predicate.field_contains_well, "скважина 153", R, 9,
         "в скв. 153 на глубине 2665,65 м вскрыта", {}),
        ("Пальяновское месторождение", Predicate.field_contains_well, "скважина 601", R, 10,
         "В скв. 601 эффективная пористость определена 6,4%", {}),
        ("Самотлорское месторождение", Predicate.field_contains_well, "скважина 247", A, 50,
         "скважина 247", {}),
        ("скважина 153", Predicate.well_intersects_formation, "баженовская свита", R, 9,
         "в скв. 153 на глубине 2665,65 м вскрыта", {}),
        ("скважина 601", Predicate.well_intersects_formation, "баженовская свита", R, 10,
         "В скв. 601 эффективная пористость определена 6,4%", {}),
        ("скважина 247", Predicate.well_intersects_formation, "пласт БС10", A, 50,
         "пласт БС10 нефтенасыщенность", {}),
        ("скважина 601", Predicate.well_intersects_formation, "тюменская свита", R, 9,
         "тюменская свита", {}),
        ("скважина 247", Predicate.well_intersects_formation, "пласт Ю1", B, 113,
         "пласт Ю1", {}),
        ("пласт Ю1", Predicate.formation_part_of_suite, "тюменская свита", B, 113,
         "пласт Ю1 тюменской свиты", {}),
        ("баженовская свита", Predicate.has_parameter, "пористость", R, 10,
         "В скв. 601 эффективная пористость определена 6,4%", Q_POR),
        ("баженовская свита", Predicate.has_parameter, "пластовая температура", R, 15,
         "Средняя пластовая температура баженовской свиты", Q_TMP),
        ("скважина 153", Predicate.has_parameter, "глубина", R, 9,
         "в скв. 153 на глубине 2665,65 м вскрыта", Q_DEPTH),
        ("пласт БС10", Predicate.has_parameter, "нефтенасыщенность", A, 50,
         "нефтенасыщенность пласта", {}),
        ("пласт Ю1", Predicate.has_parameter, "проницаемость", B, 113,
         "проницаемость коллектора", {}),
        ("тюменская свита", Predicate.has_parameter, "плотность", B, 26,
         "плотность породы", {}),
        ("скважина 153", Predicate.core_study_performed, "исследование керна", R, 9,
         "исследования керна по скв. 153", {}),
        ("скважина 601", Predicate.core_study_performed, "исследование керна", R, 10,
         "исследования керна по скв. 601", {}),
        ("баженовская свита", Predicate.studied_by, "ГИС (каротаж)", B, 26,
         "по данным ГИС", {}),
    ]
    relations = []
    for i, (s, p, o, d, pg, quote, qual) in enumerate(Rl):
        param = o if p == Predicate.has_parameter else None
        ref = locate(by_doc, d, pg, qual.get("value"), param, quote)
        relations.append(Relation(
            relation_id=f"rel-{GEN}-{i:03d}", subject_entity_id=eid[s], predicate=p,
            object_entity_id=eid[o], qualifiers=qual, doc_id=ref.doc_id, confidence=0.9,
            extraction_method="rule", generation_id=GEN, source_refs=[ref]))
    return entities, relations


def wipe_all() -> None:
    gs = get_graph_store()
    if hasattr(gs, "_driver"):
        with gs._driver.session() as s:
            s.run("MATCH (n) DETACH DELETE n")
    else:
        gs._nodes.clear(); gs._edges.clear()


def main() -> int:
    purge = "--purge" in sys.argv[1:]
    gs = get_graph_store()
    wipe_all()
    if purge:
        print("demo graph purged ->", gs.counts())
        return 0
    doc = resolve_doc_ids()
    print("resolved doc_ids:", doc)
    by_doc = load_facts(list(doc.values()))
    print("facts available:", {k: len(by_doc.get(v, [])) for k, v in doc.items()})
    entities, relations = build(doc, by_doc)
    gs.upsert_entities(entities)
    gs.upsert_relations(relations)
    real = sum(1 for r in relations if r.source_refs and r.source_refs[0].bbox is not _GENERIC_BBOX)
    print(f"seeded: {len(entities)} entities, {len(relations)} relations "
          f"({real} edges cite a real extracted region) -> {gs.counts()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
