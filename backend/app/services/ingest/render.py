"""Page rendering. PyMuPDF is an optional (`ingest`) dep, imported lazily so the base
skeleton runs without it. Coordinates/bbox live in rendered-image space at RENDER_DPI."""
from __future__ import annotations

from pathlib import Path

RENDER_DPI = 216
_ZOOM = RENDER_DPI / 72.0


def page_count(pdf_path: str) -> int:
    try:
        import fitz  # type: ignore
    except ImportError:
        return 0
    with fitz.open(pdf_path) as doc:
        return doc.page_count


def render_pages(pdf_path: str, out_dir: str, pages: list[int] | None = None) -> list[str]:
    """Render given (0-indexed) pages to PNG. Returns saved paths. No-op if PyMuPDF absent."""
    try:
        import fitz  # type: ignore
    except ImportError:
        return []
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    with fitz.open(pdf_path) as doc:
        idxs = pages if pages is not None else range(doc.page_count)
        for i in idxs:
            if i < 0 or i >= doc.page_count:
                continue
            pix = doc[i].get_pixmap(matrix=fitz.Matrix(_ZOOM, _ZOOM))
            out = str(Path(out_dir) / f"page_{i + 1:04d}.png")
            pix.save(out)
            saved.append(out)
    return saved
