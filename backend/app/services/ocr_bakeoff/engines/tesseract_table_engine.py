"""Tesseract word-box table/formula route.

This is a lightweight, fully local table-structure fallback for hackathon MVP machines where
Docling/TableFormer is installed but too slow on CPU. It uses real OCR word boxes from Tesseract,
groups words by OCR lines, splits rows on large horizontal gaps, and emits a canonical table block
with a page-local bbox. It is deliberately scoped to the table_formula route; general text OCR stays
with `tesseract-rus`.
"""
from __future__ import annotations

import re

from ..tesseract_util import ensure_tesseract_configured, tesseract_unavailable_reason
from .base import BaseEngine, EngineResult

_NUMERIC = re.compile(r"\d")


class TesseractTableEngine(BaseEngine):
    name = "tesseract-table"

    def availability(self) -> tuple[bool, str]:
        if not ensure_tesseract_configured():
            return False, tesseract_unavailable_reason()
        try:
            import pytesseract  # type: ignore
            if "rus" not in set(pytesseract.get_languages(config="")):
                return False, "rus traineddata missing"
        except Exception as exc:  # noqa: BLE001
            return False, f"tesseract unavailable: {exc}"
        return True, ""

    def model_revision(self) -> str:
        try:
            import pytesseract  # type: ignore
            return f"tesseract-table over {pytesseract.get_tesseract_version()}"
        except Exception:
            return "tesseract-table unknown"

    def _run_impl(self, image_path: str) -> EngineResult:
        ensure_tesseract_configured()
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore

        from app.schemas.common import BBox
        from app.schemas.parsed import Block, BlockType

        img = Image.open(image_path)
        text = pytesseract.image_to_string(img, lang="rus+eng")
        data = pytesseract.image_to_data(img, lang="rus+eng", output_type=pytesseract.Output.DICT)

        lines: dict[tuple[int, int, int], list[dict]] = {}
        for i, word in enumerate(data["text"]):
            w = (word or "").strip()
            if not w:
                continue
            key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
            lines.setdefault(key, []).append({
                "text": w,
                "x0": int(data["left"][i]),
                "y0": int(data["top"][i]),
                "x1": int(data["left"][i]) + int(data["width"][i]),
                "y1": int(data["top"][i]) + int(data["height"][i]),
            })

        rows: list[list[str]] = []
        coords: list[tuple[int, int, int, int]] = []
        for words in lines.values():
            words = sorted(words, key=lambda x: x["x0"])
            if len(words) < 2:
                continue
            gaps = [words[j]["x0"] - words[j - 1]["x1"] for j in range(1, len(words))]
            # Large visual gaps usually mean table columns on scanned pages.
            threshold = max(36, sorted(gaps)[len(gaps) // 2] * 2 if gaps else 36)
            cells: list[str] = []
            cur: list[str] = [words[0]["text"]]
            for gap, word in zip(gaps, words[1:]):
                if gap >= threshold:
                    cells.append(" ".join(cur))
                    cur = [word["text"]]
                else:
                    cur.append(word["text"])
            cells.append(" ".join(cur))
            # Keep rows that look tabular: several cells, or mixed text+numbers.
            if len(cells) >= 2 and (len(cells) >= 3 or any(_NUMERIC.search(c) for c in cells)):
                rows.append(cells)
                coords.extend((w["x0"], w["y0"], w["x1"], w["y1"]) for w in words)

        if not rows:
            return EngineResult(engine=self.name, available=True, model_revision=self.model_revision(),
                                text=text, markdown=text, blocks=[], bboxes=[], tables=[])

        width = max(len(r) for r in rows)
        norm_rows = [r + [""] * (width - len(r)) for r in rows[:80]]
        header = norm_rows[0]
        sep = ["---"] * width
        md_lines = [
            "| " + " | ".join(header) + " |",
            "| " + " | ".join(sep) + " |",
            *["| " + " | ".join(r) + " |" for r in norm_rows[1:]],
        ]
        markdown = "\n".join(md_lines)
        x0 = min(c[0] for c in coords)
        y0 = min(c[1] for c in coords)
        x1 = max(c[2] for c in coords)
        y1 = max(c[3] for c in coords)
        bb = BBox(x0=x0, y0=y0, x1=x1, y1=y1, granularity="table", coord_space="pixel")
        block = Block(type=BlockType.table, text=markdown, markdown=markdown, bbox=bb,
                      reading_order=0, confidence=0.65, source_engine=self.name)
        return EngineResult(
            engine=self.name,
            available=True,
            model_revision=self.model_revision(),
            text=text,
            markdown=markdown,
            blocks=[block],
            bboxes=[{"bbox": bb.model_dump(), "granularity": "table"}],
            tables=[{"markdown": markdown, "bbox": bb.model_dump()}],
        )
