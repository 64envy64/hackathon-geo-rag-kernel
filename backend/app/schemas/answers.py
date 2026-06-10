from __future__ import annotations

from pydantic import BaseModel, Field

from .common import BBox, GroundingStatus
from .query import RetrievalTrace


class Citation(BaseModel):
    citation_id: str
    doc_id: str
    filename: str = ""
    page_number: int
    chunk_id: str | None = None
    quote: str = ""
    bbox: BBox | None = None                 # primary region (best query overlap)
    bboxes: list[BBox] = Field(default_factory=list)   # all regions in the chunk (for the viewer)
    chunk_type: str = "text"   # figure_caption = VLM description (UI labels it; not page text)


class Claim(BaseModel):
    claim_text: str
    citation_ids: list[str] = Field(default_factory=list)
    supported: bool = False


class Answer(BaseModel):
    answer_id: str
    question: str
    answer: str
    claims: list[Claim] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    grounding_status: GroundingStatus = GroundingStatus.insufficient_evidence
    grounding_score: float = 0.0
    confidence: float = 0.0
    inference_mode: str = "remote"      # surfaced to UI as REMOTE/LOCAL badge
    egress: str = "none"                # none|local|remote — data-egress honesty
    route_receipt_id: str | None = None
    trace: RetrievalTrace | None = None


# The exact abstention copy. Deterministic — never LLM-discretionary.
INSUFFICIENT_EVIDENCE_RU = "Недостаточно информации в предоставленных источниках."
