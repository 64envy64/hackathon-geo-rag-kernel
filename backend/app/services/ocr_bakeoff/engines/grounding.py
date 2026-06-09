"""Parser for DeepSeek-OCR grounding output. The model emits, alongside markdown, spans:
    <|ref|>текст<|/ref|><|det|>[[x0, y0, x1, y1]]<|/det|>
with coordinates normalized to 0..999 (relative to a 1000x1000 canvas). We parse these into
normalized Blocks so the engine can pass the bbox hard gate (P1 fix — no longer TODO)."""
from __future__ import annotations

import re

from app.schemas.common import BBox
from app.schemas.parsed import Block, BlockType

_SPAN = re.compile(
    r"<\|ref\|>(?P<text>.*?)<\|/ref\|>\s*<\|det\|>\s*\[\[(?P<coords>[^\]]*?)\]\]\s*<\|/det\|>",
    re.DOTALL,
)
_TAGS = re.compile(r"<\|/?(?:ref|det)\|>")


def parse_grounding(raw: str) -> tuple[str, list[Block], list[dict]]:
    """Return (clean_text, blocks, bboxes). bboxes carry granularity for the gate."""
    blocks: list[Block] = []
    bboxes: list[dict] = []
    for order, m in enumerate(_SPAN.finditer(raw or "")):
        text = _TAGS.sub("", m.group("text")).strip()   # strip any stray nested tags from block text
        nums = [n.strip() for n in m.group("coords").split(",") if n.strip()]
        if len(nums) != 4:
            continue
        try:
            x0, y0, x1, y1 = (float(n) for n in nums)
        except ValueError:
            continue
        bb = BBox(x0=x0, y0=y0, x1=x1, y1=y1, granularity="block", coord_space="norm_1000")
        blocks.append(Block(type=BlockType.paragraph, text=text, markdown=text, bbox=bb,
                            reading_order=order, source_engine="deepseek-ocr-2"))
        bboxes.append({"bbox": bb.model_dump(), "granularity": "block"})
    # clean_text: strip the det coordinates, keep the ref text inline
    clean = _SPAN.sub(lambda m: m.group("text"), raw or "")
    clean = _TAGS.sub("", clean)
    return clean.strip(), blocks, bboxes
