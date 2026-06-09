"""Entity + relation extraction over a ParsedDocument (rule-based, deterministic). Every node and
edge carries source_refs (doc_id + page + bbox + the exact clause quote, a substring of the block).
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

from .normalize import canonicalize

_FIELD = re.compile(r"месторождени\w*\s+([А-ЯЁ][А-Яа-яёЁ-]+)|([А-ЯЁ][А-Яа-яёЁ-]+ское)\s+месторождени", re.IGNORECASE)
# capture "<adjective> свита" as ONE match (not adjective + bare "свита" separately)
_SUITE = re.compile(r"(?:[А-ЯЁа-яё-]+\s+)?свит\w*|баженовск\w+", re.IGNORECASE)
_LOCATION = re.compile(r"([А-ЯЁ][А-Яа-яёЁ-]+(?:ский|ская|ское|о-[А-ЯЁ][а-яё]+ский))\s+(?:бассейн|регион|свод|структур\w*)", re.IGNORECASE)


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
        if not f.entity:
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
                    fields = [g for m in _FIELD.finditer(clause) for g in m.groups() if g]
                    locs = [m.group(1) for m in _LOCATION.finditer(clause)]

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

    return list(entities.values()), list(relations.values())
