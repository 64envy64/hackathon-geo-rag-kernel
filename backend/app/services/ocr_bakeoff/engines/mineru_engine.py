"""MinerU2.5 adapter. Bake-off candidate; strongest table->HTML + formula->LaTeX, robust to
merged/borderless tables. Package: `mineru` / `magic_pdf`. Unavailable on CPU-only -> reported.

NOTE: MinerU's primary entrypoint is PDF-oriented; for single page images use its image path
or wrap the page PNG into a 1-page PDF. VERIFY the API on the GPU box."""
from __future__ import annotations

import importlib.util

from .base import BaseEngine, EngineResult


class MinerUEngine(BaseEngine):
    name = "mineru2.5"

    def availability(self) -> tuple[bool, str]:
        if importlib.util.find_spec("mineru") is None and importlib.util.find_spec("magic_pdf") is None:
            return False, "mineru / magic_pdf not installed (extra: ocr; GPU recommended)"
        return True, ""

    def model_revision(self) -> str:
        for mod in ("mineru", "magic_pdf"):
            try:
                m = __import__(mod)
                return f"{mod} {getattr(m, '__version__', 'unknown')}"
            except Exception:
                continue
        return "mineru unknown"

    def _run_impl(self, image_path: str) -> EngineResult:  # pragma: no cover - GPU box
        # VERIFY: wrap the page PNG as a 1-page PDF and call MinerU's pipeline; extract
        # markdown + content_list (blocks with bbox + table html + formula latex).
        import fitz  # type: ignore

        doc = fitz.open()
        rect = fitz.open(image_path)  # image as document to get size
        img_rect = rect[0].rect
        page = doc.new_page(width=img_rect.width, height=img_rect.height)
        page.insert_image(page.rect, filename=image_path)
        pdf_bytes = doc.tobytes()

        from mineru.cli.common import do_parse  # type: ignore  # VERIFY entrypoint

        result = do_parse(pdf_bytes)  # returns markdown + content list (API may differ by version)
        md = result.get("markdown", "") if isinstance(result, dict) else str(result)

        from app.schemas.common import BBox
        from app.schemas.parsed import Block, BlockType

        blocks, bboxes, tables = [], [], []
        valid_types = {t.value for t in BlockType}
        for order, c in enumerate(result.get("content_list", []) if isinstance(result, dict) else []):
            bb = BBox(**_xyxy(c["bbox"]), granularity="block") if c.get("bbox") else None
            ctype = c.get("type", "paragraph")
            # explicit value-set membership (robust; avoids relying on str-Enum identity quirks)
            btype = BlockType(ctype) if ctype in valid_types else BlockType.paragraph
            if bb is not None:
                bboxes.append({"bbox": bb.model_dump(), "granularity": "block"})
            if ctype == "table":
                tables.append({"html": c.get("html", ""), "bbox": _xyxy(c.get("bbox", []))})
            if c.get("text"):
                blocks.append(Block(type=btype, text=c["text"], markdown=c.get("md", c["text"]),
                                    bbox=bb, reading_order=order, source_engine=self.name))
        return EngineResult(engine=self.name, available=True, model_revision=self.model_revision(),
                            text=md, markdown=md, blocks=blocks, bboxes=bboxes, tables=tables)


def _xyxy(box) -> dict:
    try:
        return {"x0": float(box[0]), "y0": float(box[1]), "x1": float(box[2]), "y1": float(box[3])}
    except Exception:
        return {"x0": 0, "y0": 0, "x1": 0, "y1": 0}
