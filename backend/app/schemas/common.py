from __future__ import annotations

from enum import Enum

from pydantic import BaseModel


class BBox(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float
    granularity: str = "block"   # page|block|line|row|cell|table|figure
    render_dpi: int = 216        # coords are in rendered-image space at this DPI (reproducibility)
    coord_space: str = "pixel"   # pixel | norm_1000 (DeepSeek grounding) — adapter rescales to pixel


class SourceRef(BaseModel):
    doc_id: str
    page_number: int            # PDF page (1-indexed). printed page may differ (offset), see eval_documents.yaml
    chunk_id: str | None = None
    bbox: BBox | None = None
    quote: str | None = None    # exact substring that grounds the fact


class GroundingStatus(str, Enum):
    grounded = "grounded"
    partially_grounded = "partially_grounded"
    insufficient_evidence = "insufficient_evidence"
