"""Heuristic query planner (~15ms). It returns a concrete search plan, not just a label:
which retrieval substrates to use (vector/BM25/facts/graph/table/figure) and whether rerank
is worth paying for. This is the deterministic fallback for the agentic planner in the TZ."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re

from app.schemas.query import QueryMode

_LEX = {
    "figure": r"\bрис(?:\.|унок|унка|унке)?\b|карт\w*|разрез\w*|схем\w*|график\w*|изображ\w*",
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


@dataclass(frozen=True)
class QueryPlan:
    route: str
    use_vector: bool
    use_sparse: bool
    use_facts: bool
    use_graph: bool
    use_table_lookup: bool
    use_figure_chunks: bool
    use_rerank: bool
    reasons: list[str]

    def model_dump(self) -> dict:
        return asdict(self)


def plan_query(question: str, mode: QueryMode = QueryMode.auto) -> QueryPlan:
    route = classify(question)
    reasons = [f"classified:{route}"]
    use_facts = route in {"table", "factoid"} or bool(re.search(_LEX["table"], question.lower()))
    use_graph = route == "multi_hop"
    use_table = route == "table"
    use_figure = route == "figure"
    use_rerank = mode == QueryMode.accurate
    if mode == QueryMode.fast:
        reasons.append("mode:fast")
    elif mode == QueryMode.accurate:
        reasons.append("mode:accurate")
    if use_facts:
        reasons.append("numeric/table facts first")
    if use_graph:
        reasons.append("multi-hop graph traversal")
    if use_figure:
        reasons.append("figure-aware chunks")
    return QueryPlan(
        route=route,
        use_vector=True,
        use_sparse=True,
        use_facts=use_facts,
        use_graph=use_graph,
        use_table_lookup=use_table,
        use_figure_chunks=use_figure,
        use_rerank=use_rerank,
        reasons=reasons,
    )
