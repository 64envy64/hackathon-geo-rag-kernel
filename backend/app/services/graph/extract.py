"""Entity + relation extraction over a ParsedDocument. Rules are deterministic and always run;
an optional LLM structured extractor (GRAPH_EXTRACTION_MODE=hybrid|llm) adds NER/RE candidates.
Every accepted node/edge carries source_refs (doc_id + page + bbox + the exact clause quote).
Edges:
  HAS_PARAMETER           — reused from FACTS (well|formation -> parameter, value in qualifiers)
  WELL_INTERSECTS_FORMATION, FIELD_CONTAINS_WELL, FORMATION_PART_OF_SUITE, LOCATED_IN — clause co-occurrence
"""
from __future__ import annotations

import hashlib
import re

from app.schemas.common import BBox, SourceRef
from app.schemas.entities import Entity, EntityType
from app.schemas.parsed import BlockType, ParsedDocument
from app.schemas.relations import Predicate, Relation
from app.services.facts.extract import _CLAUSE_SPLIT, _FORMATION, _WELL, _sentences, extract_facts
from app.settings import get_settings

from .normalize import canonicalize, is_noise_entity

_FIELD = re.compile(r"месторождени\w*\s+([А-ЯЁ][А-Яа-яёЁ-]+)|([А-ЯЁ][А-Яа-яёЁ-]+ское)\s+месторождени", re.IGNORECASE)
# capture "<adjective> свита" as ONE match (not adjective + bare "свита" separately)
_SUITE = re.compile(r"(?:[А-ЯЁа-яё-]+\s+)?свит\w*|баженовск\w+", re.IGNORECASE)
_LOCATION = re.compile(r"([А-ЯЁ][А-Яа-яёЁ-]+(?:ский|ская|ское|о-[А-ЯЁ][а-яё]+ский))\s+(?:бассейн|регион|свод|структур\w*)", re.IGNORECASE)
_STUDY = re.compile(r"исследован\w*|петрофизическ\w*|фильтрационно-емкостн\w*", re.IGNORECASE)
_CORE = re.compile(r"керн\w*|образц\w*", re.IGNORECASE)

_ENTITY_TYPE_MAP = {t.value: t for t in EntityType}
_ENTITY_TYPE_ALIASES = {
    "месторождение": EntityType.field,
    "field": EntityType.field,
    "скважина": EntityType.well,
    "well": EntityType.well,
    "пласт": EntityType.formation,
    "formation": EntityType.formation,
    "свита": EntityType.suite,
    "suite": EntityType.suite,
    "горизонт": EntityType.horizon,
    "horizon": EntityType.horizon,
    "параметр": EntityType.parameter,
    "parameter": EntityType.parameter,
    "единица": EntityType.parameter,
    "unit": EntityType.parameter,
    "дата": EntityType.concept,
    "date": EntityType.concept,
    "исследование": EntityType.method,
    "study": EntityType.method,
    "метод": EntityType.method,
    "method": EntityType.method,
    "регион": EntityType.location,
    "location": EntityType.location,
}
_PREDICATE_MAP = {p.value: p for p in Predicate}
_PREDICATE_ALIASES = {
    "field_contains_well": Predicate.field_contains_well,
    "FIELD_CONTAINS_WELL": Predicate.field_contains_well,
    "well_intersects_formation": Predicate.well_intersects_formation,
    "WELL_INTERSECTS_FORMATION": Predicate.well_intersects_formation,
    "formation_part_of_suite": Predicate.formation_part_of_suite,
    "FORMATION_PART_OF_SUITE": Predicate.formation_part_of_suite,
    "has_parameter": Predicate.has_parameter,
    "HAS_PARAMETER": Predicate.has_parameter,
    "located_in": Predicate.located_in,
    "LOCATED_IN": Predicate.located_in,
    "core_study_performed": Predicate.core_study_performed,
    "CORE_STUDY_PERFORMED": Predicate.core_study_performed,
    "studied_by": Predicate.studied_by,
    "STUDIED_BY": Predicate.studied_by,
    "mentions": Predicate.mentions,
    "MENTIONS": Predicate.mentions,
}

_LLM_GRAPH_SCHEMA = {
    "type": "object",
    "properties": {
        "entities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "type": {"type": "string"},
                },
                "required": ["name", "type"],
            },
        },
        "relations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string"},
                    "subject_type": {"type": "string"},
                    "predicate": {"type": "string"},
                    "object": {"type": "string"},
                    "object_type": {"type": "string"},
                    "quote": {"type": "string"},
                    "qualifiers": {"type": "object"},
                },
                "required": ["subject", "predicate", "object", "quote"],
            },
        },
    },
    "required": ["entities", "relations"],
}

_GRAPH_SYSTEM_RU = (
    "Ты извлекаешь геологический knowledge graph из ОДНОГО фрагмента текста. "
    "Верни строго JSON: entities и relations. Типы сущностей: field, well, formation, suite, "
    "horizon, parameter, unit, date, method, location, concept. Предикаты: "
    "FIELD_CONTAINS_WELL, WELL_INTERSECTS_FORMATION, FORMATION_PART_OF_SUITE, HAS_PARAMETER, "
    "LOCATED_IN, CORE_STUDY_PERFORMED, STUDIED_BY, MENTIONS. "
    "Для каждой relation quote ОБЯЗАТЕЛЬНО должен быть точной подстрокой входного текста. "
    "Не выдумывай связей без цитаты."
)


def _h(s: str) -> str:
    return hashlib.blake2b(s.encode("utf-8"), digest_size=10).hexdigest()


def _etype_of(name: str) -> EntityType:
    if _WELL.search(name):
        return EntityType.well
    if _SUITE.search(name):
        return EntityType.suite
    if _FORMATION.search(name):
        return EntityType.formation
    return EntityType.concept


def _etype(raw: str | None) -> EntityType:
    key = (raw or "").strip()
    return _ENTITY_TYPE_MAP.get(key) or _ENTITY_TYPE_ALIASES.get(key.lower(), EntityType.concept)


def _predicate(raw: str | None) -> Predicate | None:
    key = (raw or "").strip()
    return _PREDICATE_MAP.get(key) or _PREDICATE_ALIASES.get(key) or _PREDICATE_ALIASES.get(key.lower())


def _grounded_quote(text: str, quote: str, subj: str = "", obj: str = "") -> str | None:
    quote = (quote or "").strip()
    if quote and quote in text:
        return quote
    # Best-effort salvage only when the source sentence itself contains both endpoints.
    subj_l, obj_l = subj.lower().strip(), obj.lower().strip()
    for sent in _sentences(text):
        low = sent.lower()
        if subj_l and obj_l and subj_l in low and obj_l in low:
            return sent.strip()[:240]
    return None


def _llm_blocks(parsed: ParsedDocument, max_blocks: int):
    seen = 0
    for page in parsed.pages:
        for b in page.blocks:
            if seen >= max_blocks:
                return
            if b.type in (BlockType.figure, BlockType.header, BlockType.footer) or not b.text or not b.bbox:
                continue
            # Avoid expensive calls on generic prose with no graph-bearing signals.
            if not (_WELL.search(b.text) or _FORMATION.search(b.text) or _SUITE.search(b.text)
                    or _FIELD.search(b.text) or "керн" in b.text.lower() or "исслед" in b.text.lower()):
                continue
            seen += 1
            yield b


def _unique(xs: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in xs:
        key = x.lower().strip()
        if key and key not in seen:
            seen.add(key)
            out.append(x)
    return out


def _quote_window(text: str, terms: list[str], radius: int = 220) -> str:
    """Return an exact substring around the terms, suitable for source_ref.quote."""
    low = text.lower()
    spans = []
    for term in terms:
        term = (term or "").strip()
        if not term:
            continue
        i = low.find(term.lower())
        if i >= 0:
            spans.append((i, i + len(term)))
    if not spans:
        return text.strip()[:320]
    start = max(0, min(s for s, _ in spans) - radius)
    end = min(len(text), max(e for _, e in spans) + radius)
    return text[start:end].strip()


def extract_graph(parsed: ParsedDocument, generation_id: str, tenant_id: str = "default",
                  max_refs: int = 5) -> tuple[list[Entity], list[Relation]]:
    entities: dict[str, Entity] = {}
    relations: dict[str, Relation] = {}

    def ent(name: str, etype: EntityType, sref: SourceRef) -> Entity:
        canon = canonicalize(name, etype.value)
        eid = "ent_" + _h(f"{parsed.doc_id}|{etype.value}|{canon}")
        e = entities.get(eid)
        if e is None:
            e = Entity(entity_id=eid, canonical_name=canon, entity_type=etype, aliases=[name.strip()],
                       doc_id=parsed.doc_id, tenant_id=tenant_id, source_refs=[sref], confidence=0.6,
                       generation_id=generation_id)
            entities[eid] = e
        else:
            if name.strip() and name.strip() not in e.aliases:
                e.aliases.append(name.strip())
            if len(e.source_refs) < max_refs:
                e.source_refs.append(sref)
        return e

    def rel(subj: Entity, pred: Predicate, obj: Entity, sref: SourceRef, qual: dict | None = None) -> None:
        if subj.entity_id == obj.entity_id:
            return
        rid = "rel_" + _h(f"{parsed.doc_id}|{subj.entity_id}|{pred.value}|{obj.entity_id}")
        r = relations.get(rid)
        if r is None:
            relations[rid] = Relation(relation_id=rid, subject_entity_id=subj.entity_id, predicate=pred,
                                      object_entity_id=obj.entity_id, qualifiers=qual or {},
                                      doc_id=parsed.doc_id, tenant_id=tenant_id, source_refs=[sref],
                                      confidence=0.6, extraction_method="rule", generation_id=generation_id)
        elif len(r.source_refs) < max_refs:
            r.source_refs.append(sref)

    # ── HAS_PARAMETER from FACTS (already grounded with bbox) ──
    for f in extract_facts(parsed, generation_id=generation_id, tenant_id=tenant_id):
        if not f.entity or is_noise_entity(f.entity):
            continue
        sref = SourceRef(doc_id=f.doc_id, page_number=f.page_number, bbox=f.bbox, quote=f.source_text)
        subj = ent(f.entity, _etype_of(f.entity), sref)
        param = ent(f.parameter, EntityType.parameter, sref)
        rel(subj, Predicate.has_parameter, param, sref,
            qual={"value": f.value, "raw_value": f.raw_value, "unit": f.unit})

    # ── structural edges from clause co-occurrence ──
    for page in parsed.pages:
        for b in page.blocks:
            if b.type == BlockType.figure or not b.text:
                continue
            bbox = b.bbox if isinstance(b.bbox, BBox) else None
            for sent in _sentences(b.text):
                for clause in _CLAUSE_SPLIT.split(sent):
                    if not clause.strip():
                        continue
                    sref = SourceRef(doc_id=parsed.doc_id, page_number=b.page_number, bbox=bbox,
                                     quote=clause.strip()[:240])
                    wells = [m.group(0) for m in _WELL.finditer(clause)]
                    forms = [m.group(0) for m in _FORMATION.finditer(clause)]
                    suites = [m.group(0) for m in _SUITE.finditer(clause)]
                    fields = [g for m in _FIELD.finditer(clause) for g in m.groups()
                              if g and not is_noise_entity(g)]
                    locs = [m.group(1) for m in _LOCATION.finditer(clause)
                            if not is_noise_entity(m.group(1))]

                    w_ents = [ent(w, EntityType.well, sref) for w in wells]
                    f_ents = [ent(f, EntityType.formation, sref) for f in forms]
                    s_ents = [ent(s, EntityType.suite, sref) for s in suites]
                    fld_ents = [ent(x, EntityType.field, sref) for x in fields]
                    loc_ents = [ent(x, EntityType.location, sref) for x in locs]

                    for w in w_ents:
                        for fo in f_ents:
                            rel(w, Predicate.well_intersects_formation, fo, sref)
                        for fl in fld_ents:
                            rel(fl, Predicate.field_contains_well, w, sref)
                    for fo in f_ents:
                        for su in s_ents:
                            rel(fo, Predicate.formation_part_of_suite, su, sref)
                    for loc in loc_ents:
                        for x in fld_ents + w_ents:
                            rel(x, Predicate.located_in, loc, sref)

            # ── block-level study/core relations ─────────────────────────────
            # OCR blocks from reports often hold a full paragraph where the suite mention,
            # well ids and core-study wording span multiple sentences. Clause-level rules above
            # stay precise; this block-level pass adds only grounded router edges with the whole
            # source window as quote.
            if not bbox:
                continue
            block_wells = _unique([m.group(0) for m in _WELL.finditer(b.text)])
            block_suites = _unique([m.group(0) for m in _SUITE.finditer(b.text)])
            if not block_wells or not block_suites:
                continue
            for w_raw in block_wells:
                for su_raw in block_suites:
                    quote = _quote_window(b.text, [w_raw, su_raw])
                    sref = SourceRef(doc_id=parsed.doc_id, page_number=b.page_number,
                                     chunk_id=b.block_id or None, bbox=bbox, quote=quote)
                    w_ent = ent(w_raw, EntityType.well, sref)
                    su_ent = ent(su_raw, EntityType.suite, sref)
                    rel(su_ent, Predicate.mentions, w_ent, sref, {"reason": "same_block"})

                    if _STUDY.search(b.text) and _CORE.search(b.text):
                        method_name = "исследования керна" if _CORE.search(b.text) else "петрофизические исследования"
                        study_quote = _quote_window(b.text, [w_raw, su_raw, "керн"])
                        study_ref = SourceRef(doc_id=parsed.doc_id, page_number=b.page_number,
                                              chunk_id=b.block_id or None, bbox=bbox, quote=study_quote)
                        method = ent(method_name, EntityType.method, study_ref)
                        rel(w_ent, Predicate.core_study_performed, method, study_ref,
                            {"reason": "core_or_petrophysical_study"})
                        rel(su_ent, Predicate.core_study_performed, method, study_ref,
                            {"reason": "core_or_petrophysical_study"})

    # ── Optional LLM structured extraction (open-weight via ModelGateway), with strict grounding ──
    s = get_settings()
    mode = (s.graph_extraction_mode or "rule").lower()
    if mode in ("hybrid", "llm"):
        from app.logging_config import get_logger

        from app.services.gateway import ChatRequest, Modality, get_gateway
        _glog = get_logger("graph")
        for b in _llm_blocks(parsed, max(1, s.graph_llm_max_blocks)):
            # per-BLOCK isolation: a broken/slow block degrades only ITSELF to the rule graph
            # (visible in the log), instead of silently aborting every remaining block.
            try:
                result, _receipt = get_gateway().chat(ChatRequest(
                    task="extract",
                    messages=[
                        {"role": "system", "content": _GRAPH_SYSTEM_RU},
                        {"role": "user", "content": b.text[:6000]},
                    ],
                    required_modalities=[Modality.text],
                    require_structured_outputs=True,
                    response_schema=_LLM_GRAPH_SCHEMA,
                    temperature=0.0,
                    max_tokens=900,
                ))
                obj = result.obj if isinstance(result.obj, dict) else {}
                local_entities: dict[str, Entity] = {}
                for raw in obj.get("entities", []) if isinstance(obj.get("entities"), list) else []:
                    if not isinstance(raw, dict):
                        continue
                    name = str(raw.get("name") or "").strip()
                    if not name or name.lower() not in b.text.lower() or is_noise_entity(name):
                        continue
                    sref = SourceRef(doc_id=parsed.doc_id, page_number=b.page_number,
                                     chunk_id=b.block_id or None, bbox=b.bbox, quote=name)
                    e = ent(name, _etype(raw.get("type")), sref)
                    e.confidence = max(e.confidence, 0.72)
                    local_entities[name.lower()] = e
                rels = obj.get("relations", [])
                for raw in rels if isinstance(rels, list) else []:
                    if not isinstance(raw, dict):
                        continue
                    subj_name = str(raw.get("subject") or "").strip()
                    obj_name = str(raw.get("object") or "").strip()
                    pred = _predicate(raw.get("predicate"))
                    quote = _grounded_quote(b.text, str(raw.get("quote") or ""), subj_name, obj_name)
                    if not subj_name or not obj_name or pred is None or quote is None:
                        continue
                    sref = SourceRef(doc_id=parsed.doc_id, page_number=b.page_number,
                                     chunk_id=b.block_id or None, bbox=b.bbox, quote=quote)
                    subj = local_entities.get(subj_name.lower()) or ent(subj_name, _etype(raw.get("subject_type")), sref)
                    obj_ent = local_entities.get(obj_name.lower()) or ent(obj_name, _etype(raw.get("object_type")), sref)
                    before = len(relations)
                    rel(subj, pred, obj_ent, sref,
                        qual=raw.get("qualifiers") if isinstance(raw.get("qualifiers"), dict) else None)
                    if len(relations) > before:
                        relations[next(reversed(relations))].extraction_method = "llm"
            except Exception as exc:  # noqa: BLE001 — rule graph is the fail-safe; degrade visibly
                _glog.warning("llm_graph_block_degraded_to_rule", doc_id=parsed.doc_id,
                              page=b.page_number, error=str(exc)[:160])

    return list(entities.values()), list(relations.values())
