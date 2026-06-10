"""Multi-format sources: detect the upload format and expose a UNIFORM per-format handler
(`page_count(path)` / `render_pages(path, out_dir, pages?)`) so pipeline.py and the API stay
format-agnostic. Supported: pdf | image | djvu | docx.

- pdf:   existing PyMuPDF path (RENDER_DPI=216), unchanged.
- image: 1-page document; the upload is normalized to PNG page_0001.png (PIL). ParsedPage
         width/height = image pixels; bbox space = image pixels (render_dpi kept for contract).
- djvu:  converted ONCE via `ddjvu` (djvulibre) to a cached PDF next to the upload, then the
         pdf path applies. Missing binary -> honest RuntimeError (job fails, never fakes pages).
- docx:  Docling DocumentConverter -> text/table blocks. DOCX has no pixel geometry, so blocks
         carry bbox=None and NO page PNGs are rendered (page-image endpoint will 404);
         ParsedDocument.warnings records 'no page preview for docx'. Citations work by quote.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from app.logging_config import get_logger

from . import render

log = get_logger("ingest.sources")

SUPPORTED_FORMATS = ("pdf", "docx", "image", "djvu")

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
_EXT_TO_FORMAT = {".pdf": "pdf", ".docx": "docx", ".djvu": "djvu", ".djv": "djvu",
                  **{e: "image" for e in _IMAGE_EXTS}}
_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_MIME_TO_FORMAT = {
    "application/pdf": "pdf",
    _DOCX_MIME: "docx",
    "image/vnd.djvu": "djvu",
    "image/x-djvu": "djvu",
}


def detect_format(filename: str | None, mime: str | None,
                  head_bytes: bytes | None = None) -> str | None:
    """Return one of SUPPORTED_FORMATS or None (unsupported). Magic bytes win over the
    declared mime, which wins over the file extension (uploads lie; bytes don't)."""
    ext = Path(filename or "").suffix.lower()
    head = head_bytes or b""

    if head[:4] == b"%PDF":
        return "pdf"
    if head[:4] == b"AT&T":                      # DjVu: AT&T FORM ... DJVU/DJVM
        return "djvu"
    if (head[:4] == b"\x89PNG" or head[:3] == b"\xff\xd8\xff" or head[:2] == b"BM"
            or head[:4] in (b"II*\x00", b"MM\x00*")
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")):
        return "image"
    if head[:4] == b"PK\x03\x04":                # zip container -> docx only when corroborated
        if ext == ".docx" or (mime or "").lower() == _DOCX_MIME:
            return "docx"
        return None

    m = (mime or "").split(";")[0].strip().lower()
    if m in _MIME_TO_FORMAT:
        return _MIME_TO_FORMAT[m]
    if m.startswith("image/"):
        return "image"

    return _EXT_TO_FORMAT.get(ext)


# ── per-format handlers (uniform page_count / render_pages) ──────────────────────────


class PdfSource:
    format = "pdf"

    def page_count(self, path: str) -> int:
        return render.page_count(path)

    def render_pages(self, path: str, out_dir: str, pages: list[int] | None = None) -> list[str]:
        return render.render_pages(path, out_dir, pages)

    def parse_text_layer(self, path: str, doc_id: str,
                         pages: list[int] | None = None):
        """Born-digital PDF fallback: use the embedded text layer with block bboxes.

        PyMuPDF reports block coordinates in PDF points (72 dpi); the viewer serves rendered
        PNGs at RENDER_DPI, so bbox coordinates are scaled into rendered-image pixels.
        """
        try:
            import fitz  # type: ignore
        except ImportError as exc:
            raise RuntimeError("PyMuPDF is required for PDF text-layer extraction") from exc

        from app.schemas.common import BBox
        from app.schemas.parsed import Block, BlockType, ParsedPage
        from app.services.parsing.parsed_adapter import build_parsed_document

        zoom = render.RENDER_DPI / 72.0
        parsed_pages = []
        with fitz.open(path) as doc:
            idxs = pages if pages is not None else list(range(doc.page_count))
            for i in idxs:
                if i < 0 or i >= doc.page_count:
                    continue
                page = doc[i]
                blocks = []
                for order, raw in enumerate(page.get_text("blocks")):
                    x0, y0, x1, y1, text, *_rest = raw
                    text = (text or "").strip()
                    if not text:
                        continue
                    blocks.append(Block(
                        type=BlockType.paragraph,
                        text=text,
                        markdown=text,
                        bbox=BBox(
                            x0=float(x0) * zoom,
                            y0=float(y0) * zoom,
                            x1=float(x1) * zoom,
                            y1=float(y1) * zoom,
                            granularity="block",
                            render_dpi=render.RENDER_DPI,
                        ),
                        reading_order=order,
                        confidence=1.0,
                        source_engine="pymupdf-text",
                        source_engines=["pymupdf-text"],
                    ))
                page_no = i + 1
                page_id = f"page_{doc_id}_{page_no:04d}"
                blocks = [b.model_copy(update={
                    "block_id": f"blk_{doc_id}_{page_no:04d}_{j:03d}",
                    "page_id": page_id,
                    "page_number": page_no,
                    "reading_order": j,
                }) for j, b in enumerate(blocks)]
                parsed_pages.append(ParsedPage(
                    page_id=page_id,
                    doc_id=doc_id,
                    page_number=page_no,
                    width=int(page.rect.width * zoom),
                    height=int(page.rect.height * zoom),
                    render_dpi=render.RENDER_DPI,
                    blocks=blocks,
                    ocr_confidence=1.0 if blocks else 0.0,
                    route_map={"text_layer": "pymupdf-text"},
                ))

        return build_parsed_document(
            doc_id,
            parsed_pages,
            parser_version="pymupdf-text-v1",
            route_map={"text_layer": "pymupdf-text"},
        )


class ImageSource:
    """A single image = a 1-page document. Normalized to PNG page_0001.png so the page-image
    endpoint and the bbox viewer work unchanged; bbox space = the image's own pixels."""
    format = "image"

    def page_count(self, path: str) -> int:
        return 1

    def render_pages(self, path: str, out_dir: str, pages: list[int] | None = None) -> list[str]:
        if pages is not None and 0 not in pages:
            return []
        try:
            from PIL import Image  # type: ignore
        except ImportError:
            return []
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        out = str(Path(out_dir) / "page_0001.png")
        with Image.open(path) as im:
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            im.save(out, format="PNG")
        return [out]


class DjvuSource:
    """DjVu -> PDF once via `ddjvu` (djvulibre), cached next to the upload; then the PDF path."""
    format = "djvu"

    def _cached_pdf(self, path: str) -> Path:
        return Path(str(path) + ".converted.pdf")

    def ensure_pdf(self, path: str) -> str:
        cached = self._cached_pdf(path)
        if cached.exists() and cached.stat().st_size > 0:
            return str(cached)
        if shutil.which("ddjvu") is None:
            raise RuntimeError(
                "ddjvu (djvulibre) не установлен — конвертация DjVu невозможна "
                "(brew install djvulibre)")
        try:
            subprocess.run(["ddjvu", "-format=pdf", str(path), str(cached)],
                           check=True, capture_output=True, timeout=900)
        except subprocess.CalledProcessError as exc:
            stderr = (exc.stderr or b"").decode("utf-8", "replace")[-400:]
            raise RuntimeError(f"ddjvu: ошибка конвертации DjVu -> PDF: {stderr}") from exc
        log.info("djvu_converted", src=str(path), pdf=str(cached))
        return str(cached)

    def page_count(self, path: str) -> int:
        return render.page_count(self.ensure_pdf(path))

    def render_pages(self, path: str, out_dir: str, pages: list[int] | None = None) -> list[str]:
        return render.render_pages(self.ensure_pdf(path), out_dir, pages)

    def parse_text_layer(self, path: str, doc_id: str,
                         pages: list[int] | None = None):
        return PdfSource().parse_text_layer(self.ensure_pdf(path), doc_id, pages)


class DocxSource:
    """Docling-parsed DOCX. No pixel geometry: page_count is unknown pre-parse (0), no PNGs
    are rendered, blocks carry bbox=None. Indexing/citations-by-quote still work downstream
    (bbox is Optional everywhere; the viewer falls back when no preview exists)."""
    format = "docx"
    _converter = None          # class-level cache: one Docling converter per process

    def page_count(self, path: str) -> int:
        return 0               # DOCX has no fixed pagination; filled in after parse

    def render_pages(self, path: str, out_dir: str, pages: list[int] | None = None) -> list[str]:
        return []              # no pixel geometry -> no page preview (warned in ParsedDocument)

    @classmethod
    def _get_converter(cls):
        if cls._converter is None:
            try:
                from docling.datamodel.base_models import InputFormat
                from docling.document_converter import DocumentConverter
            except ImportError as exc:
                raise RuntimeError(
                    "docling не установлен — парсинг DOCX невозможен "
                    "(uv sync --extra parse)") from exc
            cls._converter = DocumentConverter(allowed_formats=[InputFormat.DOCX])
        return cls._converter

    def parse(self, path: str, doc_id: str):
        """DOCX -> ParsedDocument (text/table blocks, bbox=None). Word parsing in Docling is
        declarative XML handling — no model weights, runs offline."""
        from app.schemas.parsed import Block, BlockType, ParsedPage
        from app.services.parsing.parsed_adapter import build_parsed_document

        conv = self._get_converter()
        result = conv.convert(Path(path))
        ddoc = result.document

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
        }

        by_page: dict[int, list[Block]] = {}
        for item, _level in ddoc.iterate_items():
            label = str(getattr(getattr(item, "label", None), "value", getattr(item, "label", "")) or "")
            btype = label_map.get(label, BlockType.paragraph)
            text = (getattr(item, "text", "") or "").strip()
            markdown = text
            table_html = None
            if btype == BlockType.table:
                try:
                    table_html = item.export_to_html(doc=ddoc)
                    markdown = item.export_to_markdown(doc=ddoc)
                    text = markdown
                except Exception as exc:  # noqa: BLE001 — keep the block even if export fails
                    log.warning("docx_table_export_failed", doc_id=doc_id, error=str(exc))
            if not text and table_html is None and btype != BlockType.figure:
                continue
            prov = getattr(item, "prov", None) or []
            page_no = int(prov[0].page_no) if prov else 1   # docling DOCX items carry no prov
            by_page.setdefault(page_no, []).append(Block(
                type=btype, text=text, markdown=markdown, bbox=None,   # DOCX: no pixel geometry
                confidence=1.0, source_engine="docling-docx", source_engines=["docling-docx"],
                table_html=table_html))

        pages = []
        for page_no in sorted(by_page) or [1]:
            page_id = f"page_{doc_id}_{page_no:04d}"
            blocks = [b.model_copy(update={
                "block_id": f"blk_{doc_id}_{page_no:04d}_{i:03d}",
                "page_id": page_id, "page_number": page_no, "reading_order": i,
            }) for i, b in enumerate(by_page.get(page_no, []))]
            pages.append(ParsedPage(page_id=page_id, doc_id=doc_id, page_number=page_no,
                                    width=0, height=0, blocks=blocks,
                                    ocr_confidence=1.0 if blocks else 0.0,
                                    route_map={"parse": "docling-docx"}))

        parsed = build_parsed_document(doc_id, pages, parser_version="docling-docx-v1",
                                       route_map={"parse": "docling-docx"})
        parsed.warnings.append("no page preview for docx")
        return parsed


_SOURCES = {"pdf": PdfSource(), "image": ImageSource(), "djvu": DjvuSource(), "docx": DocxSource()}


def get_source(fmt: str):
    src = _SOURCES.get(fmt)
    if src is None:
        raise ValueError(f"unsupported format: {fmt!r} (supported: {', '.join(SUPPORTED_FORMATS)})")
    return src
