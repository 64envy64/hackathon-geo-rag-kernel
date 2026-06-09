"""Deterministic-first entity normalization (the merge key for the graph). Handles the plan's
canonical forms BEFORE any LLM is involved:
  скв.247 / скважина №247 / скв. No 247  -> "скважина 247"
  Ю₁³ / Ю1-3 / Ю1–3 / пласт Ю1-3          -> "Ю1-3"
  БС10 / БС-10 / пласт БС10               -> "БС10"
  баженовская свита / баженовской свиты    -> "баженовская свита"
"""
from __future__ import annotations

import re

_SUB = {0x2080 + i: str(i) for i in range(10)}     # ₀..₉ -> 0..9
_SUP = {0x2070: "0", 0xB9: "1", 0xB2: "2", 0xB3: "3", 0x2074: "4", 0x2075: "5",
        0x2076: "6", 0x2077: "7", 0x2078: "8", 0x2079: "9"}

_FORMATION_PREFIX = re.compile(r"^\s*(?:пласт\w*|горизонт\w*|залеж\w*)\s+", re.IGNORECASE)
_WELL = re.compile(r"\d+")


def _desub(s: str) -> str:
    return s.translate(_SUB)


def _desup_hyphen(s: str) -> str:
    # a superscript after a code denotes a member -> render as "-N" (Ю₁³ -> Ю1-3)
    return "".join("-" + _SUP[ord(ch)] if ord(ch) in _SUP else ch for ch in s)


def normalize_well(text: str) -> str:
    m = _WELL.search(text or "")
    return f"скважина {m.group(0)}" if m else (text or "").strip().lower()


def _named_suite(low: str) -> str:
    low = re.sub(r"свит\w*", "свита", low)
    low = re.sub(r"([а-яё]+?)(?:ской|скую|ская|ского|ские)\b", r"\1ская", low)
    low = re.sub(r"\s+", " ", low).strip()
    if "свита" not in low:
        low = (low + " свита").strip()
    return low


def normalize_formation(text: str) -> str:
    t = _FORMATION_PREFIX.sub("", text or "").strip()
    low = t.lower()
    if "свит" in low or "баженов" in low:
        return _named_suite(low)
    t = _desup_hyphen(_desub(t))
    t = re.sub(r"[–—]", "-", t)
    t = re.sub(r"(?<=[A-Za-zА-Яа-яЁё])-(?=\d)", "", t)   # drop letter↔digit hyphen (БС-10 -> БС10)
    t = re.sub(r"\s+", "", t)
    return t.upper() if len(t) <= 8 else t


def canonicalize(text: str, entity_type: str) -> str:
    if entity_type == "well":
        return normalize_well(text)
    if entity_type in ("formation", "suite", "horizon", "reservoir"):
        return normalize_formation(text)
    # parameters / locations / concepts: collapse whitespace + lowercase
    return re.sub(r"\s+", " ", (text or "").strip()).lower()
