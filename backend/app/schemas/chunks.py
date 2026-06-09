from __future__ import annotations

from pydantic import BaseModel, Field

from .common import BBox


class BBoxRef(BaseModel):
    page_number: int
    bbox: BBox
    text: str = ""          # source block text — lets the retriever pick the right region per query


class Chunk(BaseModel):
    chunk_id: str
    doc_id: str
    tenant_id: str = "default"
    page_start: int
    page_end: int
    block_ids: list[str] = Field(default_factory=list)
    chunk_type: str = "text"          # text|table|figure_caption|formula|mixed
    text: str = ""
    markdown: str = ""
    token_count: int = 0
    section_path: list[str] = Field(default_factory=list)
    bbox_refs: list[BBoxRef] = Field(default_factory=list)
    parent_id: str | None = None
    is_child: bool = True
    chunk_text_hash: str = ""
    # versions (stamped so deprecation/cache/reproducibility work)
    parser_version: str = "parser-v0"
    chunker_version: str = "chunker-v0"
    embedding_model_id: str = ""
    index_version: str = "v0"        # SEMANTIC stamp (parser/chunker/embedder generation)
    generation_id: str = ""          # UNIQUE per ingest — the activation key (not index_version)
    metadata: dict = Field(default_factory=dict)  # ocr_confidence, contains_table/figure/formula
