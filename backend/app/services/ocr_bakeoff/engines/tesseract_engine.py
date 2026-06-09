"""Tesseract (rus) — CPU baseline / safety-net engine. Fully runnable here when
tesseract + the rus traineddata are installed. Provides block-level bboxes (no tables)."""
from __future__ import annotations

import shutil

from .base import BaseEngine, EngineResult


class TesseractEngine(BaseEngine):
    name = "tesseract-rus"

    def _has_lang(self) -> bool:
        try:
            import pytesseract  # type: ignore
            return "rus" in set(pytesseract.get_languages(config=""))
        except Exception:
            return False

    def availability(self) -> tuple[bool, str]:
        if shutil.which("tesseract") is None:
            return False, "tesseract binary not on PATH (brew install tesseract)"
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            return False, "pytesseract not installed (pip install pytesseract)"
        if not self._has_lang():
            return False, "rus traineddata missing (brew install tesseract-lang)"
        return True, ""

    def model_revision(self) -> str:
        try:
            import pytesseract  # type: ignore
            return f"tesseract {pytesseract.get_tesseract_version()}"
        except Exception:
            return "tesseract unknown"

    def _run_impl(self, image_path: str) -> EngineResult:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore

        from app.schemas.common import BBox
        from app.schemas.parsed import Block, BlockType

        img = Image.open(image_path)
        text = pytesseract.image_to_string(img, lang="rus")
        data = pytesseract.image_to_data(img, lang="rus", output_type=pytesseract.Output.DICT)

        # Aggregate words -> block-level Blocks (each carries text + bbox + confidence).
        n = len(data["text"])
        agg: dict[int, dict] = {}
        for i in range(n):
            word = data["text"][i].strip()
            if not word:
                continue
            bnum = data["block_num"][i]
            x0, y0 = data["left"][i], data["top"][i]
            x1, y1 = x0 + data["width"][i], y0 + data["height"][i]
            a = agg.setdefault(bnum, {"words": [], "x0": x0, "y0": y0, "x1": x1, "y1": y1, "conf": []})
            a["words"].append(word)
            a["x0"], a["y0"] = min(a["x0"], x0), min(a["y0"], y0)
            a["x1"], a["y1"] = max(a["x1"], x1), max(a["y1"], y1)
            if data["conf"][i] not in ("-1", -1):
                a["conf"].append(float(data["conf"][i]))

        blocks, bboxes = [], []
        for order, (_, a) in enumerate(sorted(agg.items())):
            bb = BBox(x0=a["x0"], y0=a["y0"], x1=a["x1"], y1=a["y1"], granularity="block")
            conf = (sum(a["conf"]) / len(a["conf"]) / 100.0) if a["conf"] else 0.0
            blocks.append(Block(type=BlockType.paragraph, text=" ".join(a["words"]),
                                markdown=" ".join(a["words"]), bbox=bb, reading_order=order,
                                confidence=round(conf, 3), source_engine=self.name))
            bboxes.append({"bbox": bb.model_dump(), "granularity": "block"})

        return EngineResult(
            engine=self.name, available=True, model_revision=self.model_revision(),
            text=text, markdown=text, blocks=blocks, bboxes=bboxes, tables=[],
        )
