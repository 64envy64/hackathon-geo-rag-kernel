"""Token counting. Heuristic default (offline); real BGE-M3 tokenizer when available.
Russian over-segments at ~2 tokens/word in XLM-R, so chars/3.3 is a reasonable estimate."""
from __future__ import annotations

import re


class HeuristicTokenCounter:
    model_id = "heuristic-ru"

    def count(self, text: str) -> int:
        text = text or ""
        words = len(re.findall(r"\w+", text))
        # ~2 BGE-M3 tokens per Russian word, plus a little for punctuation
        return max(words * 2, (len(text) + 2) // 3)


class BGEM3TokenCounter:  # pragma: no cover - needs transformers + weights
    model_id = "BAAI/bge-m3"

    def __init__(self):
        from transformers import AutoTokenizer  # type: ignore
        self._tok = AutoTokenizer.from_pretrained("BAAI/bge-m3")

    def count(self, text: str) -> int:
        return len(self._tok.encode(text or "", add_special_tokens=False))


def get_token_counter():
    try:
        return BGEM3TokenCounter()
    except Exception:
        return HeuristicTokenCounter()
