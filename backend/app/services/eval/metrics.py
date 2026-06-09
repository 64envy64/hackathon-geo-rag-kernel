"""Custom, open-weight-only eval metrics (NO ragas, NO OpenAI evaluators).

- Parsing: character error rate (normalized edit distance).
- Answering: citation accuracy (cited page == gold page), correct-abstention rate.
- Faithfulness: runs through the ModelGateway against an open-weight judge of a DIFFERENT
  family than the generator (see plan §12.3) — not implemented here, but this module is the
  home for it, so the `eval` extra never needs ragas/langchain-openai/openai.

rapidfuzz (in the `eval` extra) accelerates edit distance; a pure-python fallback keeps
the base install working without it.
"""
from __future__ import annotations


def _levenshtein(a: str, b: str) -> int:
    try:
        from rapidfuzz.distance import Levenshtein  # type: ignore
        return Levenshtein.distance(a, b)
    except ImportError:
        # pure-python fallback (O(len(a)*len(b)))
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            cur = [i]
            for j, cb in enumerate(b, 1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            prev = cur
        return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    """Character error rate in [0, 1+]. 0 == perfect OCR."""
    if not reference:
        return 0.0 if not hypothesis else 1.0
    return _levenshtein(reference, hypothesis) / len(reference)


def citation_accuracy(predicted_pages: list[int], gold_pages: list[int]) -> float:
    if not gold_pages:
        return 1.0 if not predicted_pages else 0.0
    hit = len(set(predicted_pages) & set(gold_pages))
    return hit / len(set(gold_pages))


def correct_abstention(answered: bool, answerable: bool) -> bool:
    """True when the system did the right thing on an (un)answerable question."""
    return answered == answerable
