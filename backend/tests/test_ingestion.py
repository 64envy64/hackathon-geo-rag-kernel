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
    # honest status: done ONLY when OCR indexed something; a page Tesseract reads as empty is
    # rendered + FAILED («nothing was indexed»), never silently "indexed" (audit P1 fix).
    assert j.stage in (JobStage.done, JobStage.failed)
    if j.stage == JobStage.failed:
        assert "nothing was indexed" in (j.error or "")
    assert j.rendered_pages >= 1
    assert list(Path(out).glob("page_*.png")), "render stage must produce real PNG artifacts"


def test_pdf_text_layer_indexes_when_ocr_engine_is_missing(tmp_path, monkeypatch):
    fitz = pytest.importorskip("fitz")
    pdf = tmp_path / "text-layer.pdf"
    d = fitz.open()
    page = d.new_page()
    page.insert_text((72, 72), "Пальяновская площадь баженовская свита скважина 601")
    d.save(str(pdf))
    d.close()

    from app.services.ingest import pipeline

    monkeypatch.setattr(pipeline, "_resolve_routes", lambda: {})

    store = get_store()
    doc = Document(doc_id=new_id("doc"), filename="text-layer.pdf", storage_uri=f"file://{pdf}",
                   mime_type="application/pdf", sha256="textlayer", status=DocStatus.processing)
    store.save_document(doc)
    job = Job(job_id=new_id("job"), doc_id=doc.doc_id)
    store.save_job(job)

    out = tmp_path / "rendered"
    run_ingestion({"job_id": job.job_id, "doc_id": doc.doc_id, "pdf_path": str(pdf),
                   "out_dir": str(out), "fast": False})

    j = store.get_job(job.job_id)
    assert j.stage == JobStage.done, j.error
    assert store.get_document(doc.doc_id).status == DocStatus.indexed
    assert any("text layer fallback" in e.message for e in j.events)


def test_figure_vlm_gate_uses_text_route_hints():
    from app.schemas.parsed import Block
    from app.services.ingest.pipeline import _should_run_figure_vlm
    from app.services.ocr_bakeoff.engines.base import EngineResult

    assert _should_run_figure_vlm({}) is True   # figure-only config: no text signal to filter on
    assert _should_run_figure_vlm({
        "text_ocr": EngineResult(engine="tesseract", available=True,
                                 text="Плотный текст без графических материалов")
    }) is False
    assert _should_run_figure_vlm({
        "text_ocr": EngineResult(engine="tesseract", available=True,
                                 blocks=[Block(text="Рис. 5. Структурная карта месторождения")])
    }) is True


def test_table_formula_gate_uses_text_route_hints():
    from app.schemas.parsed import Block
    from app.services.ingest.pipeline import _should_run_table_formula
    from app.services.ocr_bakeoff.engines.base import EngineResult

    assert _should_run_table_formula({}) is True
    assert _should_run_table_formula({
        "text_ocr": EngineResult(engine="tesseract", available=True,
                                 text="Обычный связный текст без числовых таблиц")
    }) is False
    assert _should_run_table_formula({
        "text_ocr": EngineResult(engine="tesseract", available=True,
                                 blocks=[Block(text="Табл. 3. Пористость, проницаемость, мД")])
    }) is True


def test_image_upload_ingests_as_one_page_document(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    img = tmp_path / "scan.jpg"
    Image.new("RGB", (200, 120), (255, 255, 255)).save(img, format="JPEG")

    store = get_store()
    doc = Document(doc_id=new_id("doc"), filename="scan.jpg", storage_uri=f"file://{img}",
                   mime_type="image/jpeg", sha256="img1", status=DocStatus.processing)
    store.save_document(doc)
    job = Job(job_id=new_id("job"), doc_id=doc.doc_id)
    store.save_job(job)

    out = tmp_path / "rendered"
    run_ingestion({"job_id": job.job_id, "doc_id": doc.doc_id, "pdf_path": str(img),
                   "format": "image", "out_dir": str(out), "fast": False})

    j = store.get_job(job.job_id)
    # blank white scan -> OCR finds nothing -> honest FAILED («nothing was indexed»); the
    # normalization artifact (page_0001.png) must exist either way.
    assert j.stage in (JobStage.done, JobStage.failed), j.error
    if j.stage == JobStage.failed:
        assert "nothing was indexed" in (j.error or "")
    assert j.rendered_pages == 1
    assert (out / "page_0001.png").exists(), "image must be normalized to PNG page_0001.png"
    assert doc.page_count == 1


def test_legacy_payload_without_format_redetects_from_file(tmp_path):
    """Broker payloads from older API versions carry no 'format' — the pipeline re-detects
    it from magic bytes and must not crash."""
    Image = pytest.importorskip("PIL.Image")
    img = tmp_path / "page.png"
    Image.new("RGB", (64, 64), (255, 255, 255)).save(img, format="PNG")

    store = get_store()
    doc = Document(doc_id=new_id("doc"), filename="page.png", storage_uri=f"file://{img}",
                   mime_type="image/png", sha256="img2", status=DocStatus.processing)
    store.save_document(doc)
    job = Job(job_id=new_id("job"), doc_id=doc.doc_id)
    store.save_job(job)

    run_ingestion({"job_id": job.job_id, "doc_id": doc.doc_id, "pdf_path": str(img),
                   "out_dir": str(tmp_path / "r"), "fast": False})
    # re-detection must not crash; blank image -> honest failed («nothing was indexed») is valid
    j = store.get_job(job.job_id)
    assert j.stage in (JobStage.done, JobStage.failed)
    if j.stage == JobStage.failed:
        assert "nothing was indexed" in (j.error or "")
