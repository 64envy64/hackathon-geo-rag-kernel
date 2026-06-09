"""Fact extraction over a ParsedDocument (engine-agnostic). Two passes:
- numeric-in-prose: a parameter keyword + a nearby number(+unit), optionally tied to a well/formation;
- table cells: 'param | value | unit'-shaped rows from a table block.
Every Fact carries its SOURCE BLOCK's page + bbox so the answer cites a local region."""
from __future__ import annotations

import re

from app.schemas.facts import Fact
from app.schemas.parsed import BlockType, ParsedDocument
from app.services.graph.normalize import canonicalize

# canonical parameter <- substring trigger
PARAM_LEX = {
    "пористост": "пористость", "проницаемост": "проницаемость",
    "нефтенасыщен": "нефтенасыщенность", "газонасыщен": "газонасыщенность",
    "водонасыщен": "водонасыщенность", "плотност": "плотность", "глубин": "глубина",
    "толщин": "толщина", "дебит": "дебит", "содержани": "содержание",
    "температур": "температура", "давлени": "давление",
    # NB: no bare "насыщенност" trigger — it's subsumed by the prefixed нефте/газо/водо forms
    # (avoids duplicate facts for the same value).
}
_UNIT = r"%|проц\.?|мД|mD|г/см3|г/см³|г·см|°[CС]|млн|млрд|тыс|д\.ед\.|долей?\s*ед|м(?:етр\w*)?"
_NUM = r"\d+(?:[.,]\d+)?"
_VAL = rf"{_NUM}(?:\s*[–—-]\s*{_NUM})?"     # value or range
# lookbehind: value must NOT be glued to a letter OR digit -> excludes '10'/'0' inside 'БС10', '1' in 'Ю1'
_VALUE_UNIT = re.compile(rf"(?<![A-Za-zА-Яа-я\d])(?P<val>{_VAL})\s*(?P<unit>{_UNIT})?", re.IGNORECASE)
_WELL = re.compile(r"скважин\w*\s*№?\s*\d+|скв\.?\s*№?\s*\d+", re.IGNORECASE)
_FORMATION = re.compile(r"пласт\w*\s*[А-Яа-яA-Za-z]{0,3}-?\d+\w*|горизонт\w*\s*[А-Яа-я]\w*\d*", re.IGNORECASE)
_SUITE = re.compile(r"баженовск\w*(?:\s+свит\w*)?|[А-ЯЁ]?[а-яё]+ск(?:ая|ой|ую|ою|ие)\s+свит\w*", re.IGNORECASE)
_FIELD = re.compile(r"[А-ЯЁ][а-яё]+ск(?:ое|ого|ом|ому)\s+месторожд\w*", re.IGNORECASE)
# split on sentence punctuation ONLY when followed by whitespace/end -> a decimal point in
# '18.5' (followed by a digit) is NOT a boundary, so the value is not truncated.
_SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+")
# abbreviations whose trailing '.' must NOT end a sentence — else 'скв. 153' is split into
# '.../скв.' and '153 ...', orphaning the well id so its value loses the entity link.
_ABBR = re.compile(r"\b(скв|рис|табл|стр|обр|пл|см|гл|им|оз)\.", re.IGNORECASE)
_ABBR_PH = "￿"


def _protect_abbr(text: str) -> str:
    return _ABBR.sub(lambda m: m.group(1) + _ABBR_PH, text)
# clause separators bound value-to-parameter attribution (no grabbing across clauses).
# A comma/semicolon/colon BETWEEN digits is a decimal/list separator, NOT a clause boundary.
_CLAUSE_SPLIT = re.compile(r"(?<!\d)[,;:](?!\d)|\sи\s|\sа\s|\sно\s")


def _sentences(text: str) -> list[str]:
    # protect abbreviation dots before splitting, restore them after (keeps the quote verbatim).
    return [s.replace(_ABBR_PH, ".") for s in _SENT_SPLIT.split(_protect_abbr(text or "")) if s.strip()]


_NSIGN = re.compile(r"№\s*\d+", re.IGNORECASE)


def _canon_entity(raw: str, etype: str) -> str:
    # canonicalize wells/formations/suites so facts attach to the SAME node a query resolves to
    # (скв. 601 -> 'скважина 601'); fields stay as printed (no canonical form needed).
    return canonicalize(raw, etype) if etype in ("well", "formation", "suite") else raw.strip()


def _entities_in(text: str) -> list[tuple[int, int, str, str]]:
    """All well/formation/suite/field mentions as (start, tie_priority, raw, type).
    Lower tie_priority wins an equal-distance tie: field < formation/suite < well (a parameter
    stated near both a well and a formation belongs to the formation)."""
    out: list[tuple[int, int, str, str]] = []
    for m in _WELL.finditer(text):
        out.append((m.start(), 2, m.group(0), "well"))
    for m in _FORMATION.finditer(text):
        out.append((m.start(), 1, m.group(0), "formation"))
    for m in _SUITE.finditer(text):
        out.append((m.start(), 1, m.group(0), "suite"))
    for m in _FIELD.finditer(text):
        out.append((m.start(), 0, m.group(0), "field"))
    return out


def _entity(text: str) -> str:
    """Query-side entity (used by lookup.py). Canonicalized so the question resolves to the
    same node the fact carries — symmetric with extraction."""
    ents = _entities_in(text)
    if not ents:
        return ""
    ents.sort(key=lambda e: (e[0], e[1]))      # first occurrence, then tie priority
    return _canon_entity(ents[0][2], ents[0][3])


def _mask_ids(text: str) -> str:
    """Blank well/№ ids (same length) so a well number isn't mistaken for a parameter VALUE."""
    def blank(m):
        return " " * (m.end() - m.start())
    return _NSIGN.sub(blank, _WELL.sub(blank, text))


def _entity_near(clause: str, pos: int) -> str:
    """The well/formation/suite NEAREST the parameter keyword owns the value (canonicalized)."""
    ents = _entities_in(clause)
    if not ents:
        return ""
    ents.sort(key=lambda e: (abs(e[0] - pos), e[1]))   # nearest; formation/suite/field win a tie over well
    return _canon_entity(ents[0][2], ents[0][3])


def _norm_value(raw: str) -> str:
    return re.sub(r"\s+", "", raw).replace(",", ".").replace("—", "-").replace("–", "-")


def extract_facts(parsed: ParsedDocument, generation_id: str, tenant_id: str = "default",
                  index_version: str = "v1") -> list[Fact]:
    facts: list[Fact] = []
    seq = 0
    for page in parsed.pages:
        for b in page.blocks:
            if b.type == BlockType.figure:
                continue
            for sent in _sentences(b.text or ""):
                for clause in _CLAUSE_SPLIT.split(sent):     # bound attribution to one clause
                    low = clause.lower()
                    triggers = {canon: key for key, canon in PARAM_LEX.items() if key in low}
                    if not triggers:
                        continue
                    masked = _mask_ids(clause)               # so a well id is not read as a value
                    for canon, key in triggers.items():
                        pos = low.find(key)
                        m = _VALUE_UNIT.search(masked, pos)  # value AFTER the parameter, same clause
                        if not m or not m.group("val"):
                            continue
                        raw = m.group("val").strip()
                        unit = (m.group("unit") or "").strip() or None   # only inline unit (no block-wide guess)
                        ent = _entity_near(clause, pos)      # nearest entity owns the parameter
                        seq += 1
                        facts.append(Fact(
                            fact_id=f"fact_{generation_id}_{seq}", entity=ent, parameter=canon,
                            value=_norm_value(raw), raw_value=raw, unit=unit, doc_id=parsed.doc_id,
                            tenant_id=tenant_id, page_number=b.page_number, bbox=b.bbox,
                            confidence=round(b.confidence or 0.5, 3), source_text=clause.strip()[:240],
                            extraction_method="table" if b.type == BlockType.table else "rule",
                            index_version=index_version, generation_id=generation_id))
    return facts
