"""Heuristic-first query router (~15ms). LLM fallback only on low confidence (later).
Russian trigger lexicon per the plan §10."""
from __future__ import annotations

import re

_LEX = {
    "figure": r"рис|рисунок|карт|разрез|схем|график|изобра",
    "table": r"таблиц|значени|сколько|чему равн|пористост|проницаемост|нефтенасыщ|%|мД|г/см|содержани",
    "multi_hop": r"в каких|связаны|которые|где проводил|перечисли",
    "summary": r"опиши|обзор|охарактеризуй|что такое|классификац",
}


def classify(question: str) -> str:
    q = question.lower()
    for route, pat in _LEX.items():
        if re.search(pat, q):
            return route
    return "factoid"
