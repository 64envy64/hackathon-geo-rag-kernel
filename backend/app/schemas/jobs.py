from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class JobStage(str, Enum):
    queued = "queued"
    render = "render"
    ocr = "ocr"
    layout = "layout"
    chunk = "chunk"
    ner = "ner"
    embed = "embed"
    graph = "graph"
    done = "done"
    failed = "failed"


class JobEvent(BaseModel):
    stage: JobStage
    page: int | None = None
    pages_total: int | None = None
    progress: float = 0.0   # 0..1
    message: str = ""


class Job(BaseModel):
    job_id: str
    doc_id: str
    stage: JobStage = JobStage.queued
    progress: float = 0.0
    fast_ingestion: bool = False
    rendered_dir: str | None = None
    rendered_pages: int = 0
    events: list[JobEvent] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    duration_ms: int = 0
