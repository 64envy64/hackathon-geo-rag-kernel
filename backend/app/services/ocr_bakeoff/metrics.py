"""Bake-off metrics. All deterministic, no LLM. CER needs human gold; the other signals
(number/term exact-match, formula/table preservation, bbox availability, repetition guard,
latency) work without full-text gold and feed the hard gates."""
from __future__ import annotations

import re
import unicodedata


def normalize_ru(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace(" ", " ")
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def _levenshtein(a: str, b: str) -> int:
    try:
        from rapidfuzz.distance import Levenshtein  # type: ignore
        return Levenshtein.distance(a, b)
    except ImportError:
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            cur = [i]
            for j, cb in enumerate(b, 1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            prev = cur
        return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    """Normalized character error rate. Lower is better; 0 == perfect."""
    ref, hyp = normalize_ru(reference), normalize_ru(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return _levenshtein(ref, hyp) / len(ref)


_NUMTOK = re.compile(r"\d[\d.,]*\d|\d")


def number_match(text: str, expected_numbers: list[str]) -> tuple[float, list[str]]:
    """Exact-match fraction of expected numbers/units (e.g. '98,50', '1859'). Extracts MAXIMAL
    number tokens so '21' does NOT match inside '210'/'1521' and '98,50' not inside '198,50' —
    while still matching a number at end of a sentence ('98,50.'). comma/period equivalent."""
    if not expected_numbers:
        return 1.0, []
    norm = normalize_ru(text)
    toks: set[str] = set()
    for raw in _NUMTOK.findall(norm):
        t = raw.strip(".,")
        toks |= {t, t.replace(",", "."), t.replace(".", ",")}
    missed = []
    for num in expected_numbers:
        n = num.lower().strip()
        variants = {n, n.replace(",", "."), n.replace(".", ",")}
        if not (variants & toks):
            missed.append(num)
    found_n = len(expected_numbers) - len(missed)
    return found_n / len(expected_numbers), missed


def term_match(text: str, expected_terms: list[str]) -> tuple[float, list[str]]:
    if not expected_terms:
        return 1.0, []
    norm = normalize_ru(text)
    missed = [t for t in expected_terms if normalize_ru(t) not in norm]
    return (len(expected_terms) - len(missed)) / len(expected_terms), missed


# Genuine math markers only. (Dropped the bare '/letter' alt — it false-fired on 'и/или', 'км/ч'.)
_MATH = re.compile(r"[=∑∫√≈≤≥]|\\frac|\\sum|\\int|[A-Za-zА-Яа-я]\s*[_^]\s*\w|\b\d+\s*/\s*\d+\b")


def formula_preservation(text: str, markdown: str) -> float:
    """Heuristic: did any math structure survive? (presence of operators / sub-superscripts /
    fractions). 1.0 if math markers present, else 0.0. Refine with LaTeX round-trip later."""
    blob = (markdown or "") + "\n" + (text or "")
    return 1.0 if _MATH.search(blob) else 0.0


def table_preservation(markdown: str, tables: list[dict]) -> float:
    """Heuristic: structured table present? markdown pipe-rows OR html <table> OR tables[]."""
    if tables:
        return 1.0
    md = markdown or ""
    if "<table" in md.lower():
        return 1.0
    pipe_rows = sum(1 for ln in md.splitlines() if ln.count("|") >= 2)
    return 1.0 if pipe_rows >= 2 else 0.0


def repetition_ratio(text: str, n: int = 6) -> float:
    """Loop/hallucination guard: fraction of repeated n-grams. High => model is looping.
    Uses a smaller n for short outputs so tight loops ('итого итого итого ...') still trip."""
    toks = normalize_ru(text).split()
    if len(toks) < 4:
        return 0.0
    if len(toks) < n * 2:
        n = 2
    grams = [" ".join(toks[i:i + n]) for i in range(len(toks) - n + 1)]
    if not grams:
        return 0.0
    uniq = len(set(grams))
    return 1.0 - (uniq / len(grams))


def repetition_failed(text: str, threshold: float = 0.5) -> bool:
    return repetition_ratio(text) >= threshold


def bbox_availability(granularities: set[str]) -> dict:
    return {g: (g in granularities) for g in ("page", "block", "line", "table", "row", "cell")}
