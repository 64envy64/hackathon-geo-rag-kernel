"""PaddleOCR-VL adapter. Bake-off candidate (Apache-2.0, strong Cyrillic, layout+table+formula).
Recommended serving: vLLM/SGLang. Unavailable on a CPU-only box -> reported, not crashed.

NOTE: the exact PaddleOCR-VL python entrypoint should be VERIFIED on the GPU box at build time;
the call below is the documented PP-StructureV3/PaddleOCR-VL shape and is guarded."""
from __future__ import annotations

import importlib.util

from .base import BaseEngine, EngineResult


class PaddleOCRVLEngine(BaseEngine):
    name = "paddleocr-vl"

    def __init__(self):
        self._pipe = None   # lazy: load the heavy pipeline ONCE, not per page

    def availability(self) -> tuple[bool, str]:
        if importlib.util.find_spec("paddleocr") is None and importlib.util.find_spec("paddleocr_vl") is None:
            return False, "paddleocr / paddleocr-vl not installed (extra: ocr; serve via vLLM)"
        return True, ""

    def model_revision(self) -> str:
        try:
            import paddleocr  # type: ignore
            return f"paddleocr {getattr(paddleocr, '__version__', 'unknown')}"
        except Exception:
            return "paddleocr-vl unknown"

    def _run_impl(self, image_path: str) -> EngineResult:  # pragma: no cover - GPU box
        # VERIFY this entrypoint against the installed PaddleOCR-VL release before trusting.
        from paddleocr import PPStructureV3  # type: ignore

        from app.schemas.common import BBox
        from app.schemas.parsed import Block

        if self._pipe is None:
            self._pipe = PPStructureV3()
        out = self._pipe.predict(image_path)
        text_parts, bboxes, tables, blocks = [], [], [], []
        order = 0
        for item in out:
            for region in getattr(item, "parsing_res_list", []) or []:
                block_text = region.get("content", "") or region.get("text", "")
                box = region.get("block_bbox") or region.get("bbox")
                btype = _map_type(region.get("label", region.get("type", "paragraph")))
                bb = BBox(**_xyxy(box), granularity="block") if box else None
                if block_text:
                    text_parts.append(block_text)
                    blocks.append(Block(type=btype, text=block_text, markdown=block_text, bbox=bb,
                                        reading_order=order, source_engine=self.name))
                    order += 1
                if bb is not None:
                    bboxes.append({"bbox": bb.model_dump(), "granularity": "block"})
                if str(btype) == "table":
                    tables.append({"html": region.get("html", ""), "bbox": _xyxy(box) if box else None})
        text = "\n".join(text_parts)
        return EngineResult(engine=self.name, available=True, model_revision=self.model_revision(),
                            text=text, markdown=text, blocks=blocks, bboxes=bboxes, tables=tables)


def _xyxy(box) -> dict:
    try:
        x0, y0, x1, y1 = box[0], box[1], box[2], box[3]
        return {"x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1)}
    except Exception:
        return {"x0": 0, "y0": 0, "x1": 0, "y1": 0}


def _map_type(label):
    from app.schemas.parsed import BlockType
    s = str(label).lower()
    for key in ("title", "heading", "table", "formula", "figure", "caption", "list"):
        if key in s:
            return BlockType(key) if key != "heading" else BlockType.heading
    return BlockType.paragraph
