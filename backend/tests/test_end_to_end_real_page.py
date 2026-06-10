"""Real OCR end-to-end on an actual corpus page (real Cyrillic):
render -> Tesseract -> ParsedDocument -> chunks -> hybrid index -> retrieve -> cited answer.
Skips cleanly if PyMuPDF / tesseract-rus / the corpus PDF are absent."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.schemas.query import QueryRequest
from app.services.answer.answerer import answer_question
from app.services.indexing.build import index_parsed_document
from app.services.ocr_bakeoff.engines.tesseract_engine import TesseractEngine
from app.services.parsing.parsed_adapter import build_parsed_document, parsed_page
from app.services.retrieval.retriever import retrieve
from app.settings import REPO_ROOT

PDF_NAME = "geokniga-geologiya-i-geohimiya-nefti-i-gaza.img.pdf"


def _find_pdf() -> Path | None:
    for d in (REPO_ROOT / "data" / "corpus", REPO_ROOT / "..", REPO_ROOT / "data" / "samples"):
        p = (d / PDF_NAME).resolve()
        if p.exists():
            return p
    return None


def test_real_page_ocr_to_cited_answer(tmp_path):
    fitz = pytest.importorskip("fitz")
    pytest.importorskip("PIL")
    pdf = _find_pdf()
    if pdf is None:
        pytest.skip(f"{PDF_NAME} not present")
    if not TesseractEngine().availability()[0]:
        pytest.skip("tesseract-rus not available")

    # render PDF page 6 (intro) to PNG
    png = tmp_path / "page_0006.png"
    with fitz.open(str(pdf)) as d:
        d[5].get_pixmap(matrix=fitz.Matrix(3.0, 3.0)).save(str(png))

    res = TesseractEngine().run(str(png))
    assert res.available and res.text.strip(), "tesseract produced no text"

    from PIL import Image
    with Image.open(png) as im:
        w, h = im.size
    page = parsed_page("docE2E", 6, {"text_ocr": res}, w, h)
    parsed = build_parsed_document("docE2E", [page])
    n = index_parsed_document(parsed)
    assert n >= 1, "no chunks indexed from the real page"

    trace = retrieve(QueryRequest(question="геология и геохимия нефти и газа", tenant_id="default"))
    assert trace.candidates, "hybrid retrieval found nothing on the real OCR'd page"
    top = trace.candidates[0]
    assert top.page_number == 6
    assert top.bbox is not None, "citation must carry a local page-region bbox"

    ans = answer_question(QueryRequest(question="геология и геохимия нефти и газа"), trace)
    assert ans.citations and ans.citations[0].page_number == 6
    assert ans.citations[0].bbox is not None
    assert ans.grounding_status.value != "insufficient_evidence"
