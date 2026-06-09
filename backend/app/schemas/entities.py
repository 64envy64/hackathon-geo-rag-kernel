from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

from .common import SourceRef


class EntityType(str, Enum):
    field = "field"            # месторождение
    well = "well"              # скважина
    formation = "formation"    # пласт
    suite = "suite"            # свита
    horizon = "horizon"        # горизонт
    reservoir = "reservoir"    # залежь
    lithology = "lithology"    # порода
    parameter = "parameter"    # пористость, проницаемость, ...
    method = "method"          # метод исследования
    location = "location"      # регион / бассейн / структура
    organization = "organization"
    concept = "concept"        # для concept-профиля (термин/определение)
    unknown = "unknown"


class Entity(BaseModel):
    entity_id: str
    canonical_name: str        # normalized merge key (e.g. "скважина 247", "Ю1-3", "БС10")
    entity_type: EntityType
    aliases: list[str] = Field(default_factory=list)
    doc_id: str
    tenant_id: str = "default"
    source_refs: list[SourceRef] = Field(default_factory=list)
    confidence: float = 0.0
    generation_id: str = ""    # unique per ingest — activation key (replace-on-reingest)
