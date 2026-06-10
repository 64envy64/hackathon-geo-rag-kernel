"""New OCR engines (P0 OCR-routes, engine half): route registry, Docling engine availability
contract (fast, no weight loading), Ollama VLM offline behavior. Default-suite tests are
OFFLINE and never load model weights (M1/8GB target); the real Docling run is opt-in via
DOCLING_BAKEOFF=1/RUN_DOCLING_TESTS=1 (first call downloads/loads layout models — 10-30s+,
needs cached artifacts; see DoclingEngine.availability)."""
from __future__ import annotations

import os

import pytest

from app.services.ocr_bakeoff.engines import (
    ALL_ENGINES,
    DoclingEngine,
    OllamaVLMEngine,
    OpenRouterVLMEngine,
    get_engine_by_name,
)


def test_registry_order_keeps_role_specific_engines_separate():
    names = [E().name for E in ALL_ENGINES]
    assert names == ["tesseract-rus", "tesseract-table", "docling", "paddleocr-vl",
                     "mineru2.5", "deepseek-ocr-2", "openrouter-vlm", "gemma3-vlm"]
    # the two VLM (figure-description) engines stay LAST — never a text-OCR default
    assert names[-2:] == ["openrouter-vlm", "gemma3-vlm"]
    assert get_engine_by_name("tesseract-table") is not None
    assert get_engine_by_name("docling") is not None
    assert get_engine_by_name("gemma3-vlm") is not None
    assert get_engine_by_name("openrouter-vlm") is not None


def test_ollama_vlm_unavailable_offline():
    # conftest pins NO_NETWORK=true -> egress gate must fail closed BEFORE any HTTP probe.
    ok, reason = OllamaVLMEngine().availability()
    assert ok is False
    assert "NO_NETWORK" in reason


def test_openrouter_vlm_unavailable_offline():
    # conftest pins NO_NETWORK=true -> the remote VLM route must fail closed (no egress),
    # network-free (pure settings/policy check), and never crash on run().
    ok, reason = OpenRouterVLMEngine().availability()
    assert ok is False
    assert "NO_NETWORK" in reason or "remote" in reason
    res = OpenRouterVLMEngine().run("/nonexistent/page.png")
    assert res.available is False
    assert res.unavailable_reason


def test_ollama_vlm_run_reports_unavailable_not_crash():
    res = OllamaVLMEngine().run("/nonexistent/page.png")
    assert res.available is False
    assert res.unavailable_reason


def test_openai_base_url_normalization():
    from app.services.ocr_bakeoff.engines.ollama_vlm_engine import _openai_base

    assert _openai_base("http://localhost:11434/v1") == "http://localhost:11434/v1"
    assert _openai_base("http://localhost:11434/v1/") == "http://localhost:11434/v1"
    assert _openai_base("http://localhost:11434") == "http://localhost:11434/v1"


def test_ollama_vlm_falls_back_to_full_page_when_docling_layout_missing(tmp_path, monkeypatch):
    Image = pytest.importorskip("PIL.Image")

    from app.services.ocr_bakeoff.engines.base import EngineResult
    import httpx
    import app.services.ocr_bakeoff.engines.ollama_vlm_engine as omod

    png = tmp_path / "page.png"
    Image.new("RGB", (120, 80), (240, 240, 240)).save(png)

    class FakeDocling:
        def run(self, _image_path: str):
            return EngineResult(engine="docling", available=False,
                                unavailable_reason="layout artifacts missing")

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "На странице показана геологическая схема."}}]}

    def fake_post(_url, json, timeout):
        content = json["messages"][0]["content"]
        assert "страницу как графический материал" in content[0]["text"]
        assert content[1]["type"] == "image_url"
        assert timeout == 120.0
        return FakeResponse()

    monkeypatch.setattr(omod, "DoclingEngine", FakeDocling)
    monkeypatch.setattr(httpx, "post", fake_post)

    res = omod.OllamaVLMEngine()._run_impl(str(png))

    assert res.available is True
    assert res.blocks and res.blocks[0].text.startswith("На странице")
    assert res.blocks[0].bbox.x1 == 120
    assert res.blocks[0].bbox.y1 == 80
    assert res.error is None
    assert res.bbox_granularities() == {"block"}


def test_docling_availability_is_fast_and_never_loads_weights():
    eng = DoclingEngine()
    ok, reason = eng.availability()
    assert isinstance(ok, bool)
    if not ok:
        assert reason            # honest reason (not installed / artifacts not cached)
    # availability() must NOT build the converter (10-30s model load is lazy in _run_impl)
    assert DoclingEngine._converter is None or os.environ.get("RUN_DOCLING_TESTS") == "1"


def test_docling_unavailable_run_does_not_crash(monkeypatch):
    import app.services.ocr_bakeoff.engines.docling_engine as dmod

    monkeypatch.setattr(dmod, "_artifacts_present", lambda: False)
    eng = DoclingEngine()
    ok, reason = eng.availability()
    if ok:   # docling importable but artifacts patched away -> must be honest
        pytest.fail("availability must be False when layout artifacts are absent")
    res = eng.run("/nonexistent/page.png")
    assert res.available is False and res.unavailable_reason == reason


@pytest.mark.skipif(os.environ.get("RUN_DOCLING_TESTS") != "1",
                    reason="real Docling layout run is opt-in: RUN_DOCLING_TESTS=1 "
                           "(loads layout/TableFormer models — slow, needs cached artifacts)")
def test_docling_engine_real_run_smoke(tmp_path):
    """Opt-in smoke: render a tiny born-digital PDF page to PNG and run the full Docling
    pipeline (layout + tables + OCR) on it. Asserts the EngineResult contract only."""
    fitz = pytest.importorskip("fitz")
    pytest.importorskip("docling")

    pdf = tmp_path / "page.pdf"
    d = fitz.open()
    page = d.new_page()
    page.insert_text((72, 72), "Баженовская свита. Пористость 12 %.", fontsize=14)
    d.save(str(pdf))
    d.close()
    from app.services.ingest.sources import get_source
    png = get_source("pdf").render_pages(str(pdf), str(tmp_path / "out"))[0]

    eng = DoclingEngine()
    ok, reason = eng.availability()
    if not ok:
        pytest.skip(f"docling not operational here: {reason}")
    res = eng.run(png)
    assert res.engine == "docling" and res.available
    assert res.error is None, res.error
    assert res.blocks, "born-digital text page must yield at least one block"
    for b in res.blocks:
        if b.bbox is not None:
            assert b.bbox.coord_space == "pixel"
            assert 0 <= b.bbox.x0 <= b.bbox.x1
            assert 0 <= b.bbox.y0 <= b.bbox.y1
    assert "ocr=" in res.model_revision
