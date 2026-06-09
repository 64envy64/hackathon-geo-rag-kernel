"""Numeric claim gate — runs AFTER answer generation. Every VALUE number in the answer must
match a FACT (value/raw_value) or a value-bearing number in a cited chunk; otherwise the
offending claim is dropped, and if nothing grounded remains the answer abstains.

A "value number" is a FREE-STANDING number. We exclude, on both sides, only HIGH-CONFIDENCE
identifier shapes so genuine values aren't lost and IDs aren't mistaken for claims:
- well / number-sign refs:  скв.247, скважина 247, №247
- page/figure/table refs:    стр.99, рис.5, табл.7
- short alphanumeric codes:  БС10, Ю1-3, CH4, H2S, м3   (1-3 leading letters + digits)
- a digit glued to a letter on the left (lookbehind) is never a value.
Scope (honest): the gate catches the realistic hallucination — a free-standing fabricated value
("пористость 99 %"). It does NOT try to catch a value disguised AS an identifier (e.g. "CH99"),
because the demo answers must be allowed to mention real IDs (БС10/скв.247) without abstaining."""
from __future__ import annotations

import re

from app.schemas.facts import Fact

# value number: NOT glued to a letter/digit on the LEFT. We intentionally do NOT exclude a
# trailing letter — a value glued to a unit ('1500м', '99мД', '0,72кг') is still a VALUE and must
# be checkable by the gate. Entity codes (БС10/CH99/Ю1-3) are already removed by `_CODE` in _clean.
_NUM = re.compile(r"(?<![A-Za-zА-Яа-яЁё\d])\d+(?:[.,]\d+)?")
# page/figure/table refs (ambiguous short с./п./гл. require a dot — they're also prepositions)
_REF = re.compile(
    r"(?:стр|страниц\w*|рисун\w*|рис|таблиц\w*|табл|глав\w*|пункт|№)\.?\s*\d+|(?:с|п|гл|no?)\.\s*\d+",
    re.IGNORECASE)
# well / number-sign references whose digits are IDs, not values
_WELLNUM = re.compile(
    r"(?:скважин\w*|скв)\.?\s*(?:№|n|no\.?)?\s*\d+|№\s*\d+",
    re.IGNORECASE,
)
# PRECISE short alphanumeric code: 1-3 leading letters + optional hyphen + digits
# (БС10, БС-10, Ю1-3, Ю-1, CH4, H2S, м3).
# Tight on purpose so it does NOT eat long words ("значение99") or pure ranges ("60-65").
_CODE = re.compile(r"\b[A-Za-zА-Яа-яЁё]{1,3}[-–—]?\d+[A-Za-zА-Яа-я0-9-]*\b")
# unicode spaces (NBSP / narrow NBSP / thin / figure space) used as thousands separators
_USPACE = re.compile(r"[    ]")
_CLAUSE_SPLIT = re.compile(r"(?<!\d)[,;:](?!\d)|\sи\s|\sа\s|\sно\s")
_UNIT = re.compile(
    # 'м(?!л)' so 'млн'/'млрд' are NOT canonicalized to the metre unit 'м'
    r"\s*(?P<unit>%|проц\.?|мД|mD|г/см3|г/см³|°[CС]|м(?!л)(?:етр\w*)?)",
    re.IGNORECASE,
)


def _join_thousands(text: str) -> str:
    return re.sub(r"(\d)\s(?=\d{3}\b)", r"\1", text or "")


def _clean(text: str) -> str:
    """Strip refs + entity/unit IDs and normalize unicode spaces, so only VALUE numbers remain."""
    t = _USPACE.sub(" ", text or "")
    # Order matters: "скв. № 247 0,72" must remove the whole well id before the
    # generic "№247" ref stripper sees it; otherwise it can leave "скв. 0,72".
    t = _WELLNUM.sub(" ", t)
    t = _REF.sub(" ", t)
    t = _CODE.sub(" ", t)
    return _join_thousands(t)


def numbers_in(text: str) -> set[str]:
    return {m.group(0).replace(",", ".") for m in _NUM.finditer(_clean(text))}


class NumericEvidence(set):
    """Set-like grounded numbers plus scoped evidence for parameter/unit checks."""

    def __init__(self):
        super().__init__()
        self.scoped: dict[str, list[tuple[set[str], str | None]]] = {}

    def add_evidence(self, number: str, params: set[str] | None = None, unit: str | None = None) -> None:
        self.add(number)
        self.scoped.setdefault(number, []).append((params or set(), unit))


def _params_in(text: str) -> set[str]:
    from app.services.facts.extract import PARAM_LEX
    low = (text or "").lower()
    return {canon for key, canon in PARAM_LEX.items() if key in low}


def _canon_unit(unit: str | None) -> str | None:
    if not unit:
        return None
    u = unit.lower().replace("проц.", "проц").strip()
    if u in {"%", "проц"}:
        return "%"
    if u == "md" or u == "мд":
        return "мд"
    if u.startswith("г/см"):
        return "г/см3"
    if u.startswith("°"):
        return "c"
    if u.startswith("м") and not u.startswith(("млн", "млрд", "мд")):
        return "м"
    return u


def _unit_after(text: str, end: int) -> str | None:
    m = _UNIT.match(text[end:])
    return _canon_unit(m.group("unit")) if m else None


def _mentions(text: str) -> list[tuple[str, set[str], str | None]]:
    cleaned = _clean(text)
    out: list[tuple[str, set[str], str | None]] = []
    for clause in _CLAUSE_SPLIT.split(cleaned):
        params = _params_in(clause)
        for m in _NUM.finditer(clause):
            out.append((m.group(0).replace(",", "."), params, _unit_after(clause, m.end())))
    return out


def grounded_numbers(facts: list[Fact], chunk_texts: list[str]) -> NumericEvidence:
    g = NumericEvidence()
    for f in facts:
        params = {f.parameter} if f.parameter else set()
        for n in numbers_in(f.value) | numbers_in(f.raw_value):
            g.add_evidence(n, params, _canon_unit(f.unit))
    for t in chunk_texts:
        for n, params, unit in _mentions(t):
            g.add_evidence(n, params, unit)
    return g


def ungrounded_numbers(text: str, grounded: set[str]) -> set[str]:
    if not isinstance(grounded, NumericEvidence):
        return {n for n in numbers_in(text) if n not in grounded}

    missing: set[str] = set()
    for n, params, unit in _mentions(text):
        if n not in grounded:
            missing.add(n)
            continue
        if not params and not unit:
            continue
        candidates = grounded.scoped.get(n, [])
        if not any(
            (not params or bool(params & ev_params))
            and (not unit or ev_unit is None or ev_unit == unit)
            for ev_params, ev_unit in candidates
        ):
            missing.add(n)
    return missing
