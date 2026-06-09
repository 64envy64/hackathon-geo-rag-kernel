from __future__ import annotations

from pydantic import BaseModel

from .common import BBox


class Fact(BaseModel):
    """FACTS-store row. Numeric/constrained queries hit this with an exact-match filter
    FIRST (vector search is backup) so Scenario 1/3 stay robust even when table parsing
    is imperfect. Populated from recognized tables AND numeric-in-prose extraction."""

    fact_id: str
    entity: str = ""             # "скважина 247" / "пласт БС10" / "Уренгойское м-е"
    entity_id: str | None = None
    parameter: str               # "нефтенасыщенность" | "пористость" | "содержание CH4" | "глубина"
    value: str                   # normalized number/range, e.g. "0.72" / "60-65"
    raw_value: str = ""          # as printed, e.g. "0,72"
    unit: str | None = None      # "%" | "м" | "мД" | "доля"
    doc_id: str
    tenant_id: str = "default"
    page_number: int             # PDF page (not printed)
    bbox: BBox | None = None
    confidence: float = 0.0
    source_text: str = ""        # exact substring where the number was found
    extraction_method: str = "rule"  # rule|table|llm
    index_version: str = "v1"        # semantic stamp
    generation_id: str = ""          # UNIQUE per ingest — activation key (replace-on-reingest)
