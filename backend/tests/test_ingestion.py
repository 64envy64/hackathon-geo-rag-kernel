"""P1b/P1c: render stage produces real page PNGs, and the pipeline runs from a
broker-serializable dict payload while reopening the store itself."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.schemas.documents import Document, DocStatus
from app.schemas.jobs import Job, JobStage
from app.services.ingest.pipeline import run_ingestion
from app.store import get_store, new_id


def test_payload_is_json_serializable_and_pipeline_reopens_store(tmp_path):
    store = get_store()
    doc = Document(doc_id=new_id("doc"), filename="x.pdf", storage_uri="file:///x",
                   mime_type="application/pdf", sha256="deadbeef", status=DocStatus.processing)
    store.save_document(doc)
    job = Job(job_id=new_id("job"), doc_id=doc.doc_id)
    store.save_job(job)

    payload = {"job_id": job.job_id, "doc_id": doc.doc_id,
               "pdf_path": "/nonexistent/missing.pdf", "out_dir": str(tmp_path / "r"), "fast": False}
    json.dumps(payload)  # must be serializable for a real broker

    run_ingestion(payload)  # no live objects passed; reopens store
    # missing file with PyMuPDF absent -> 0 pages, stub stages still complete (done),
    # with PyMuPDF present -> render raises -> job marked failed. Both are valid, non-crashing.
    assert store.get_job(job.job_id).stage in (JobStage.done, JobStage.failed)


def test_render_produces_real_pngs(tmp_path):
    fitz = pytest.importorskip("fitz")  # only when the `ingest` extra is installed
    pdf = tmp_path / "one.pdf"
    d = fitz.open()
    page = d.new_page()
    page.insert_text((72, 72), "Тест кириллицы")
    d.save(str(pdf))
    d.close()

    store = get_store()
    doc = Document(doc_id=new_id("doc"), filename="one.pdf", storage_uri=f"file://{pdf}",
                   mime_type="application/pdf", sha256="abc", status=DocStatus.processing)
    store.save_document(doc)
    job = Job(job_id=new_id("job"), doc_id=doc.doc_id)
    store.save_job(job)

    out = tmp_path / "rendered"
    run_ingestion({"job_id": job.job_id, "doc_id": doc.doc_id, "pdf_path": str(pdf),
                   "out_dir": str(out), "fast": False})

    j = store.get_job(job.job_id)
    assert j.stage == JobStage.done
    assert j.rendered_pages >= 1
    assert list(Path(out).glob("page_*.png")), "render stage must produce real PNG artifacts"
