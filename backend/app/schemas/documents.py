from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class DocStatus(str, Enum):
    uploaded = "uploaded"
    processing = "processing"
    indexed = "indexed"
    failed = "failed"


class Document(BaseModel):
    doc_id: str
    tenant_id: str = "default"
    filename: str
    storage_uri: str                      # opaque (local-fs default, MinIO opt-in)
    mime_type: str
    file_size_bytes: int = 0
    sha256: str
    page_count: int = 0
    language_hint: str = "ru"
    status: DocStatus = DocStatus.uploaded
    parser_version: str = "parser-v0"
    metadata: dict = Field(default_factory=dict)


class UploadResponse(BaseModel):
    doc_id: str
    job_id: str
    status: DocStatus
    deduplicated: bool = False
