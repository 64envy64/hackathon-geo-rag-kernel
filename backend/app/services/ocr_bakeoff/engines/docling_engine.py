"""Docling engine — layout + TableFormer + OCR over ONE page image (Apache-2.0, runs on CPU).
Bake-off candidate for the text route; also the layout substrate for the figure-VLM route.

- OCR backend picked at init by availability: tesseract CLI (rus) first, else rapidocr;
  recorded in model_revision (no silent swaps).
- availability() is FAST and honest: import presence + cached model artifacts only — it never
  loads weights (first real model load is 10-30s and happens lazily inside _run_impl).
- Docling prov bboxes carry their own coord origin; we convert to TOP-LEFT and rescale from
  docling page units to actual image pixels (coord_space='pixel', granularity block/table).
- The converter is cached as a CLASS attribute: one model load per process, shared by the
  OllamaVLM engine (which reuses this layout to find figure crops).
"""
from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

from app.logging_config import get_logger

from .base import BaseEngine, EngineResult

log = get_logger("ocr.docling")


def _hub_cache_dir() -> Path:
    if os.environ.get("HUGGINGFACE_HUB_CACHE"):
        return Path(os.environ["HUGGINGFACE_HUB_CACHE"])
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]) / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def _artifacts_present() -> bool:
    """Cached layout-model artifacts (HF hub cache or docling's own models dir). A directory
    check only — cheap, no downloads, no weight loading."""
    hub = _hub_cache_dir()
    if hub.is_dir():
        for pat in ("models--*docling-layout*", "models--ds4sd--docling-models*"):
            if any(hub.glob(pat)):
                return True
    docling_models = Path(os.environ.get("DOCLING_ARTIFACTS_PATH",
                                         str(Path.home() / ".cache" / "docling" / "models")))
    if docling_models.is_dir() and any(p.is_dir() for p in docling_models.iterdir()):
        return True
    return False


def _pick_ocr() -> tuple[object | None, str]:
    """(ocr_options, kind). Tesseract CLI (rus) preferred — present on the dev box; rapidocr
    as fallback. Returns (None, 'none') when neither exists (layout/tables still run)."""
    from docling.datamodel.pipeline_options import RapidOcrOptions, TesseractCliOcrOptions

    if shutil.which("tesseract") is not None:
        return TesseractCliOcrOptions(lang=["rus"]), "tesseract-cli-rus"
    if importlib.util.find_spec("rapidocr") or importlib.util.find_spec("rapidocr_onnxruntime"):
        return RapidOcrOptions(), "rapidocr"
    return None, "none"


class DoclingEngine(BaseEngine):
    name = "docling"

    _converter = None              # class-level cache: ONE model load per process
    _ocr_kind: str = "unset"

    def availability(self) -> tuple[bool, str]:
        if os.environ.get("DOCLING_BAKEOFF", "").lower() not in {"1", "true", "yes", "on"}:
            return False, "docling CPU bake-off disabled by default (set DOCLING_BAKEOFF=1 to enable)"
        if importlib.util.find_spec("docling") is None:
            return False, "docling not installed (uv sync --extra parse)"
        if not _artifacts_present():
            return False, ("docling layout model artifacts not cached "
                           "(run `docling-tools models download` once with network)")
        return True, ""

    def model_revision(self) -> str:
        try:
            from importlib.metadata import version
            return f"docling {version('docling')} · ocr={type(self)._ocr_kind}"
        except Exception:
            return f"docling unknown · ocr={type(self)._ocr_kind}"

    @classmethod
    def _get_converter(cls):
        if cls._converter is None:
            # Lazy heavy import + model load (10-30s on first call) — never in availability().
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            from docling.document_converter import DocumentConverter, ImageFormatOption

            opts = PdfPipelineOptions()
            opts.do_table_structure = True               # TableFormer
            ocr_options, kind = _pick_ocr()
            cls._ocr_kind = kind
            if ocr_options is not None:
                opts.do_ocr = True
                opts.ocr_options = ocr_options
            else:
                opts.do_ocr = False
                log.warning("docling_no_ocr_backend",
                            detail="ни tesseract, ни rapidocr недоступны — layout/таблицы без OCR")
            cls._converter = DocumentConverter(
                allowed_formats=[InputFormat.IMAGE],
                format_options={InputFormat.IMAGE: ImageFormatOption(pipeline_options=opts)},
            )
            log.info("docling_converter_ready", ocr=kind)
        return cls._converter

    def _run_impl(self, image_path: str) -> EngineResult:
        from PIL import Image  # type: ignore

        from app.schemas.common import BBox
        from app.schemas.parsed import Block, BlockType

        conv = self._get_converter()
        result = conv.convert(Path(image_path))
        ddoc = result.document

        with Image.open(image_path) as im:
            img_w, img_h = im.size
        page = next(iter(ddoc.pages.values()), None)
        page_w = float(getattr(getattr(page, "size", None), "width", 0) or img_w)
        page_h = float(getattr(getattr(page, "size", None), "height", 0) or img_h)
        sx = img_w / page_w if page_w else 1.0
        sy = img_h / page_h if page_h else 1.0

        label_map = {
            "title": BlockType.title,
            "section_header": BlockType.heading,
            "text": BlockType.paragraph,
            "paragraph": BlockType.paragraph,
            "list_item": BlockType.list,
            "table": BlockType.table,
            "picture": BlockType.figure,
            "caption": BlockType.caption,
            "formula": BlockType.formula,
            "code": BlockType.paragraph,
            "page_header": BlockType.header,
            "page_footer": BlockType.footer,
            "document_index": BlockType.toc,
        }

        text_parts: list[str] = []
        blocks: list[Block] = []
        bboxes: list[dict] = []
        tables: list[dict] = []
        order = 0
        for item, _level in ddoc.iterate_items():
            raw_label = getattr(item, "label", "")
            label = str(getattr(raw_label, "value", raw_label) or "")
            btype = label_map.get(label, BlockType.paragraph)

            bb = None
            prov = getattr(item, "prov", None) or []
            if prov:
                # docling uses BOTTOMLEFT origin for pdf-like pages; to_top_left_origin()
                # converts based on the bbox's own coord_origin, then we rescale docling
                # page units -> actual image pixels (top-left pixel space).
                tl = prov[0].bbox.to_top_left_origin(page_height=page_h)
                gran = "table" if btype == BlockType.table else "block"
                bb = BBox(x0=tl.l * sx, y0=tl.t * sy, x1=tl.r * sx, y1=tl.b * sy,
                          granularity=gran, coord_space="pixel")

            text = (getattr(item, "text", "") or "").strip()
            markdown = text
            table_html = None
            if btype == BlockType.table:
                try:
                    table_html = item.export_to_html(doc=ddoc)            # otsl -> html
                    markdown = item.export_to_markdown(doc=ddoc)          # markdown grid
                    text = markdown
                except Exception as exc:  # noqa: BLE001 — keep the block; structure is best-effort
                    log.warning("docling_table_export_failed", error=str(exc))
                tables.append({"html": table_html or "",
                               "bbox": bb.model_dump() if bb else None})
            elif btype == BlockType.formula and text:
                markdown = f"${text}$"                                    # latex when present

            if not text and table_html is None and btype != BlockType.figure:
                continue
            if text:
                text_parts.append(text)
            blocks.append(Block(type=btype, text=text, markdown=markdown, bbox=bb,
                                reading_order=order, source_engine=self.name,
                                table_html=table_html))
            order += 1
            if bb is not None:
                bboxes.append({"bbox": bb.model_dump(), "granularity": bb.granularity})

        text = "\n".join(text_parts)
        return EngineResult(engine=self.name, available=True, model_revision=self.model_revision(),
                            text=text, markdown=text, blocks=blocks, bboxes=bboxes, tables=tables)
