from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

from .common import SourceRef


class Predicate(str, Enum):
    field_contains_well = "FIELD_CONTAINS_WELL"
    well_intersects_formation = "WELL_INTERSECTS_FORMATION"
    formation_part_of_suite = "FORMATION_PART_OF_SUITE"
    has_parameter = "HAS_PARAMETER"              # well|formation -> parameter (value in qualifiers)
    located_in = "LOCATED_IN"                    # field|well -> location
    studied_by = "STUDIED_BY"                    # entity -> method
    core_study_performed = "CORE_STUDY_PERFORMED"  # well|formation|field -> core/lab study method
    mentions = "MENTIONS"                        # generic concept co-occurrence


# traversal whitelist — only these predicates are followed (graph is a router, not a free-for-all)
ALLOWED_PREDICATES = {p.value for p in Predicate}


class Relation(BaseModel):
    relation_id: str
    subject_entity_id: str
    predicate: Predicate
    object_entity_id: str
    qualifiers: dict = Field(default_factory=dict)   # e.g. {"value":"0.72","unit":"доля"}
    doc_id: str
    tenant_id: str = "default"
    # EVERY edge MUST carry evidence — enforced at upsert (an edge without source_refs is rejected).
    source_refs: list[SourceRef] = Field(default_factory=list)
    confidence: float = 0.0
    extraction_method: str = "rule"   # rule|llm|hybrid
    generation_id: str = ""           # unique per ingest — activation key
