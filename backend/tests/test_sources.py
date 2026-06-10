"""Multi-format sources (P0 parser): format detection, per-format handlers (pdf/image/djvu/docx),
bbox=None tolerance downstream, and the upload allow-list. Everything here runs OFFLINE and
fast — no model weights, no network, no docker."""
from __future__ import annotations

import io

import pytest

from app.services.ingest.sources import (
    DjvuSource,
    DocxSource,
    ImageSource,
    PdfSource,
    detect_format,
    get_source,
)

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


# ── detect_format ────────────────────────────────────────────────────────────────────


def test_detect_format_by_magic_bytes_wins_over_extension():
    assert detect_format("renamed.png", None, b"%PDF-1.7 rest") == "pdf"
    assert detect_format("scan.pdf", None, b"AT&TFORM\x00\x00\x00\x00DJVM") == "djvu"
    assert detect_format("x.bin", None, b"\x89PNG\r\n\x1a\n") == "image"
    assert detect_format("x.bin", None, b"\xff\xd8\xff\xe0rest") == "image"
    assert detect_format("x.bin", None, b"II*\x00abcd") == "image"
    assert detect_format("x.bin", None, b"RIFF\x00\x00\x00\x00WEBP") == "image"


def test_detect_format_zip_is_docx_only_when_corroborated():
    zip_head = b"PK\x03\x04\x14\x00"
    assert detect_format("report.docx", None, zip_head) == "docx"
    assert detect_format("upload.bin", _DOCX_MIME, zip_head) == "docx"
    assert detect_format("archive.zip", "application/zip", zip_head) is None


def test_detect_format_by_mime_then_extension():
    assert detect_format("noext", "application/pdf", b"") == "pdf"
    assert detect_format("noext", "image/jpeg", b"") == "image"
    assert detect_format("noext", "image/vnd.djvu", b"") == "djvu"
    assert detect_format("a.djv", None, b"") == "djvu"
    assert detect_format("a.tiff", None, b"") == "image"
    assert detect_format("a.docx", None, b"") == "docx"
    assert detect_format("a.PDF", None, b"") == "pdf"


def test_detect_format_rejects_unsupported():
    assert detect_format("malware.exe", "application/x-msdownload", b"MZ\x90\x00") is None
    assert detect_format("notes.txt", "text/plain", b"hello") is None
    assert detect_format(None, None, b"") is None


def test_get_source_known_and_unknown():
    assert isinstance(get_source("pdf"), PdfSource)
    assert isinstance(get_source("image"), ImageSource)
    assert isinstance(get_source("djvu"), DjvuSource)
    assert isinstance(get_source("docx"), DocxSource)
    with pytest.raises(ValueError):
        get_source("epub")


# ── pdf handler (fabricated tiny PDF) ────────────────────────────────────────────────


def test_pdf_source_page_count_and_render(tmp_path):
    fitz = pytest.importorskip("fitz")
    pdf = tmp_path / "one.pdf"
    d = fitz.open()
    d.new_page().insert_text((72, 72), "Тест кириллицы")
    d.save(str(pdf))
    d.close()

    src = get_source("pdf")
    assert src.page_count(str(pdf)) == 1
    saved = src.render_pages(str(pdf), str(tmp_path / "out"))
    assert len(saved) == 1 and saved[0].endswith("page_0001.png")


# ── image handler (1-page doc, normalized PNG, pixel bbox space) ─────────────────────


def test_image_source_normalizes_to_png_page_0001(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    jpg = tmp_path / "scan.jpg"
    Image.new("RGB", (320, 200), (250, 250, 250)).save(jpg, format="JPEG")

    src = get_source("image")
    assert src.page_count(str(jpg)) == 1
    saved = src.render_pages(str(jpg), str(tmp_path / "out"))
    assert len(saved) == 1 and saved[0].endswith("page_0001.png")
    with Image.open(saved[0]) as im:
        assert im.format == "PNG"
        assert im.size == (320, 200)   # ParsedPage width/height = image pixels (bbox space)


def test_image_source_respects_explicit_page_filter(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    png = tmp_path / "p.png"
    Image.new("RGB", (10, 10)).save(png, format="PNG")
    src = get_source("image")
    assert src.render_pages(str(png), str(tmp_path / "out"), pages=[3]) == []


# ── djvu handler (honest failure without djvulibre) ──────────────────────────────────


def test_djvu_source_errors_honestly_without_ddjvu(tmp_path, monkeypatch):
    import app.services.ingest.sources as sources_mod

    monkeypatch.setattr(sources_mod.shutil, "which", lambda _: None)
    djvu = tmp_path / "book.djvu"
    djvu.write_bytes(b"AT&TFORM\x00\x00\x00\x00DJVU")
    with pytest.raises(RuntimeError, match="djvulibre"):
        get_source("djvu").ensure_pdf(str(djvu))


def test_djvu_source_reuses_cached_pdf(tmp_path, monkeypatch):
    import app.services.ingest.sources as sources_mod

    djvu = tmp_path / "book.djvu"
    djvu.write_bytes(b"AT&TFORM\x00\x00\x00\x00DJVU")
    cached = tmp_path / "book.djvu.converted.pdf"
    cached.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setattr(sources_mod.shutil, "which", lambda _: None)   # binary missing is FINE
    assert get_source("djvu").ensure_pdf(str(djvu)) == str(cached)     # cache short-circuits


# ── bbox=None tolerance through the chunker (docx-like ParsedDocument) ───────────────


def _docx_like_parsed(doc_id: str = "doc_docx_test"):
    """A ParsedDocument exactly like DocxSource.parse() emits: bbox=None everywhere."""
    from app.schemas.parsed import Block, BlockType, ParsedDocument, ParsedPage

    blocks = [
        Block(block_id="b0", page_id="p1", page_number=1, type=BlockType.heading,
              text="Геология Баженовской свиты", reading_order=0, confidence=1.0,
              source_engine="docling-docx"),
        Block(block_id="b1", page_id="p1", page_number=1, type=BlockType.paragraph,
              text="Пористость пласта составляет 12 процентов по данным скважины 153.",
              reading_order=1, confidence=1.0, source_engine="docling-docx"),
        Block(block_id="b2", page_id="p1", page_number=1, type=BlockType.table,
              text="| Параметр | Значение |\n| Пористость | 12 % |", reading_order=2,
              confidence=1.0, source_engine="docling-docx",
              table_html="<table><tr><td>Пористость</td><td>12 %</td></tr></table>"),
    ]
    page = ParsedPage(page_id="p1", doc_id=doc_id, page_number=1, width=0, height=0,
                      blocks=blocks, ocr_confidence=1.0)
    return ParsedDocument(doc_id=doc_id, pages=[page], warnings=["no page preview for docx"])


def test_chunker_tolerates_bbox_none_blocks():
    from app.services.chunking.chunker import chunk_document

    chunks = chunk_document(_docx_like_parsed())
    children = [c for c in chunks if c.is_child]
    assert children, "docx-like blocks (bbox=None) must still produce chunks"
    assert all(c.bbox_refs == [] for c in chunks), "no bbox -> no bbox_refs, never a crash"
    table_children = [c for c in children if c.chunk_type == "table"]
    assert table_children, "table block must survive as a standalone child"


def test_indexing_tolerates_bbox_none_blocks():
    from app.services.indexing.build import index_parsed_document

    n = index_parsed_document(_docx_like_parsed("doc_docx_idx"))
    assert n > 0, "bbox=None document must still be embeddable/indexable (citations by quote)"


# ── docx handler (real Docling parse; offline — Word backend needs no model weights) ──


def test_docx_source_parses_offline_with_bbox_none(tmp_path):
    pytest.importorskip("docling")
    docx = pytest.importorskip("docx")   # python-docx ships with the docling extra

    f = tmp_path / "report.docx"
    d = docx.Document()
    d.add_heading("Геология Баженовской свиты", level=1)
    d.add_paragraph("Пористость составляет 12 процентов. Скважина 153.")
    tbl = d.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Параметр"
    tbl.cell(0, 1).text = "Значение"
    tbl.cell(1, 0).text = "Пористость"
    tbl.cell(1, 1).text = "12 %"
    d.save(str(f))

    src = get_source("docx")
    assert src.page_count(str(f)) == 0          # unknown pre-parse: no fixed pagination
    assert src.render_pages(str(f), str(tmp_path / "out")) == []   # no pixel geometry

    parsed = src.parse(str(f), "doc_docx_real")
    assert "no page preview for docx" in parsed.warnings
    assert parsed.pages and parsed.pages[0].blocks
    assert all(b.bbox is None for p in parsed.pages for b in p.blocks)
    from app.schemas.parsed import BlockType
    types = {b.type for p in parsed.pages for b in p.blocks}
    assert BlockType.heading in types
    tables = [b for p in parsed.pages for b in p.blocks if b.type == BlockType.table]
    assert tables and tables[0].table_html and "Пористость" in tables[0].table_html


def test_docx_pipeline_end_to_end_indexes_without_preview(tmp_path):
    pytest.importorskip("docling")
    docx = pytest.importorskip("docx")

    from app.schemas.documents import DocStatus, Document
    from app.schemas.jobs import Job, JobStage
    from app.services.ingest.pipeline import run_ingestion
    from app.store import get_store, new_id

    f = tmp_path / "memo.docx"
    d = docx.Document()
    d.add_paragraph("Баженовская свита: пористость 12 процентов, скважина 153.")
    d.save(str(f))

    store = get_store()
    doc = Document(doc_id=new_id("doc"), filename="memo.docx", storage_uri=f"file://{f}",
                   mime_type=_DOCX_MIME, sha256="x", status=DocStatus.processing)
    store.save_document(doc)
    job = Job(job_id=new_id("job"), doc_id=doc.doc_id)
    store.save_job(job)

    run_ingestion({"job_id": job.job_id, "doc_id": doc.doc_id, "pdf_path": str(f),
                   "format": "docx", "out_dir": str(tmp_path / "r"), "fast": False})

    j = store.get_job(job.job_id)
    assert j.stage == JobStage.done, j.error
    assert j.rendered_pages == 0
    assert "no page preview for docx" in j.warnings
    assert doc.page_count >= 1


# ── upload allow-list (415 RU message) ───────────────────────────────────────────────


def test_upload_rejects_unsupported_format_with_415():
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    r = client.post("/documents",
                    files={"file": ("malware.exe", io.BytesIO(b"MZ\x90\x00"),
                                    "application/x-msdownload")})
    assert r.status_code == 415
    assert "Неподдерживаемый формат" in r.json()["detail"]


def test_upload_accepts_png_image():
    Image = pytest.importorskip("PIL.Image")
    from fastapi.testclient import TestClient

    from app.main import app

    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (255, 255, 255)).save(buf, format="PNG")
    client = TestClient(app)
    r = client.post("/documents",
                    files={"file": ("scan.png", io.BytesIO(buf.getvalue()), "image/png")})
    assert r.status_code == 200
    body = r.json()
    assert body["doc_id"].startswith("doc_")
