"""ParsedDocument contract — the engine-AGNOSTIC normalized representation that every OCR
engine's EngineResult is adapted into. Downstream (chunker, index, citations) depends ONLY
on this, never on a specific engine. Tables/formulas/figures may come from DIFFERENT engines
(multi-route), all merged here."""
from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

from .common import BBox


class BlockType(str, Enum):
    title = "title"
    heading = "heading"
    paragraph = "paragraph"
    table = "table"
    formula = "formula"
    figure = "figure"
    caption = "caption"
    list = "list"
    toc = "toc"
    header = "header"
    footer = "footer"
    unknown = "unknown"


class Block(BaseModel):
    """Canonical downstream-ready block. Engine adapters MUST fill text/type/reading_order
    and SHOULD fill bbox+confidence; page_id/page_number/block_id are assigned by the
    ParsedDocument adapter (engines are page-agnostic)."""
    block_id: str = ""
    page_id: str = ""
    page_number: int = 0
    type: BlockType = BlockType.paragraph
    text: str = ""
    markdown: str = ""
    bbox: BBox | None = None
    reading_order: int = 0
    confidence: float = 0.0
    source_engine: str = ""
    source_engines: list[str] = Field(default_factory=list)  # provenance after multi-route merge
    # for tables: structured payload (html/cells) lives here
    table_html: str | None = None


class ParsedPage(BaseModel):
    page_id: str
    doc_id: str
    page_number: int            # PDF page (1-indexed)
    printed_page: int | None = None
    width: int = 0
    height: int = 0
    render_dpi: int = 216
    blocks: list[Block] = Field(default_factory=list)
    ocr_confidence: float = 0.0
    route_map: dict[str, str] = Field(default_factory=dict)  # task -> engine used


class ParsedDocument(BaseModel):
    doc_id: str
    schema_version: str = "1.0"
    parser_version: str = "parser-v0"
    pages: list[ParsedPage] = Field(default_factory=list)
    outline: list[dict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    route_map: dict[str, str] = Field(default_factory=dict)  # doc-level task -> engine
