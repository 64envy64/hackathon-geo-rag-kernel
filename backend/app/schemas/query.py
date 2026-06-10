from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, model_validator

from .common import BBox
from .facts import Fact


class QueryMode(str, Enum):
    auto = "auto"
    fast = "fast"        # RRF only, no reranker
    accurate = "accurate"  # RRF + cross-encoder rerank


class QueryFilters(BaseModel):
    doc_ids: list[str] = Field(default_factory=list)
    page_range: tuple[int, int] | None = None
    entity_types: list[str] = Field(default_factory=list)
    years: list[int] = Field(default_factory=list)


class QueryRequest(BaseModel):
    question: str
    filters: QueryFilters = Field(default_factory=QueryFilters)
    # Backward-compatible shortcut for simple clients/smoke scripts. The canonical API field is
    # filters.doc_ids; this is copied there before retrieval/facts/graph routing.
    doc_ids: list[str] = Field(default_factory=list, exclude=True)
    mode: QueryMode = QueryMode.auto
    top_k: int = 8
    include_trace: bool = True
    tenant_id: str = "default"

    @model_validator(mode="after")
    def _merge_shortcut_filters(self):
        if self.doc_ids and not self.filters.doc_ids:
            self.filters.doc_ids = list(self.doc_ids)
        return self


class RetrievedChunk(BaseModel):
    chunk_id: str
    doc_id: str
    page_number: int
    score: float
    text: str = ""
    text_preview: str = ""
    bbox: BBox | None = None          # primary citation target (best query-overlap region)
    bboxes: list[BBox] = Field(default_factory=list)   # all candidate regions in the chunk
    section_path: list[str] = Field(default_factory=list)
    source: str = ""  # hybrid|facts|graph|figure|visual, optionally suffixed with +rerank
    chunk_type: str = "text"  # text|table|figure_caption|formula|mixed (figure -> not numeric-gate evidence)


class RetrievalTrace(BaseModel):
    route: str = "hybrid"
    retrieved: int = 0
    reranked: int = 0
    reranker_model_id: str = ""       # empty in fast/auto modes; concrete id in accurate mode
    rerank_candidate_cap: int = 0     # plan gate: cross-encoder sees <=20 candidates
    candidates: list[RetrievedChunk] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)   # exact-match numeric facts (page+bbox)
    subgraph: dict = Field(default_factory=dict)      # {entities, relations} that routed the answer
    query_plan: dict = Field(default_factory=dict)    # planner decisions surfaced for audit/UI
