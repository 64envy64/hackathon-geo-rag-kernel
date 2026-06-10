"""Eval harness: the 5-rung baseline ladder (BM25 / dense / hybrid / hybrid+rerank / full) over a
question set, with model-INDEPENDENT metrics (retrieval recall, citation accuracy, correct
abstention, graph routing) plus answer-content metrics that only mean something with a real LLM.

Honest scope: with the offline StubProvider the LLM text is a placeholder, so faithfulness /
answer-contains / numeric correctness require a real gateway; the retrieval-side metrics do not.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from app.schemas.query import QueryFilters, QueryMode, QueryRequest
from app.services.answer.answerer import answer_question
from app.services.retrieval.retriever import RetrievalConfig, retrieve


@dataclass
class EvalQuestion:
    id: str
    question: str
    expected_pages: list[int] = field(default_factory=list)
    expected_answer_contains: list[str] = field(default_factory=list)
    answerable: bool = True
    requires_report: bool = False
    qtype: str = "factoid"
    doc_ids: list[str] = field(default_factory=list)        # retrieval filter (usually empty = all docs)
    expected_doc_ids: list[str] = field(default_factory=list)  # gold doc(s) for doc-aware recall
    gold_value: str | None = None
    expected_entities: list[str] = field(default_factory=list)


def _expected_hit(items, exp_docs: set[str], exp_pages: set[int]):
    """Doc-aware: page numbers collide across docs, so a recall hit needs the RIGHT doc+page.
    Returns None when there is no gold target (e.g. abstention questions)."""
    if exp_docs and exp_pages:
        return any(getattr(c, "doc_id", None) in exp_docs and c.page_number in exp_pages for c in items)
    if exp_docs:
        return any(getattr(c, "doc_id", None) in exp_docs for c in items)
    if exp_pages:
        return any(c.page_number in exp_pages for c in items)
    return None


# the 5-rung ladder (each a RetrievalConfig); same answerer + question set so deltas are attributable
LADDER: list[tuple[str, RetrievalConfig]] = [
    ("bm25", RetrievalConfig(retrieval_mode="sparse", use_rerank=False, use_facts=False, use_graph=False)),
    ("dense", RetrievalConfig(retrieval_mode="dense", use_rerank=False, use_facts=False, use_graph=False)),
    ("hybrid", RetrievalConfig(retrieval_mode="hybrid", use_rerank=False, use_facts=False, use_graph=False)),
    ("hybrid+rerank", RetrievalConfig(retrieval_mode="hybrid", use_rerank=True, use_facts=False, use_graph=False)),
    ("full", RetrievalConfig(retrieval_mode="hybrid", use_rerank=True, use_facts=True, use_graph=True)),
]


def _gold_number_present(gold_value: str, text: str) -> bool:
    """Standalone-number match (avoids gold '18' matching '180'); decimals normalized , -> ."""
    g = re.escape(gold_value.strip().replace(",", "."))
    return re.search(rf"(?<![\d.,]){g}(?![\d.,])", text.replace(",", ".")) is not None


def _term_relevance(expected_terms: list[str], answer: str) -> float | None:
    if not expected_terms:
        return None
    ans = (answer or "").lower()
    return round(sum(1 for t in expected_terms if t.lower() in ans) / len(expected_terms), 3)


def _entity_metrics(expected_entities: list[str], answer: str) -> tuple[float | None, float | None]:
    if not expected_entities:
        return None, None
    gold = {e.lower().strip() for e in expected_entities if e.strip()}
    pred = {e for e in gold if e in (answer or "").lower()}
    # precision over gold-substring matches is TAUTOLOGICAL (always 1.0 when non-empty) — report
    # None until an independent extractor exists; recall vs the gold set is the honest signal.
    recall = round(len(pred) / len(gold), 3) if gold else None
    return None, recall


def _faithfulness_proxy(ans) -> bool | None:
    answered = ans.grounding_status.value != "insufficient_evidence"
    if not answered:
        return None   # abstention is scored by abstention_correct; True here inflates the mean
    citation_ids = {c.citation_id for c in ans.citations}
    if not ans.claims:
        return False
    return all(cl.citation_ids and set(cl.citation_ids) <= citation_ids for cl in ans.claims)


def _claim_cited_pages(ans) -> list | None:
    """Citations actually REFERENCED by claims (claim-level). None when claims carry no ids —
    then the caller falls back to all citations (and the metric is weaker, see README)."""
    by_id = {c.citation_id: c for c in ans.citations}
    refs = [by_id[cid] for cl in (ans.claims or []) for cid in (cl.citation_ids or []) if cid in by_id]
    return refs or None


def _evaluate_question(q: EvalQuestion, cfg: RetrievalConfig, assess_content: bool) -> dict:
    req = QueryRequest(question=q.question, mode=QueryMode.auto, top_k=8,
                       filters=QueryFilters(doc_ids=q.doc_ids), include_trace=True)
    t0 = time.perf_counter()
    trace = retrieve(req, cfg)
    ans = answer_question(req, trace)
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    answered = ans.grounding_status.value != "insufficient_evidence"
    # a stubbed gateway can hide behind a wrong env label — gate content metrics by the CALL's
    # actual egress (stub provider stamps 'remote-simulated'), not by configuration alone.
    assess_content = assess_content and ans.egress != "remote-simulated"
    ans_low = (ans.answer or "").lower()
    exp_docs, exp_pages = set(q.expected_doc_ids), set(q.expected_pages)
    # claim-level when the LLM linked claims->citations; else all citations (weaker, by design)
    cite_hit = _expected_hit(_claim_cited_pages(ans) or ans.citations, exp_docs, exp_pages)
    # graph "routed" == traversal found an actual EDGE (relation), not merely an entity name match
    relations = (ans.trace.subgraph or {}).get("relations") if ans.trace else None
    is_multihop = q.qtype.startswith("multi_hop")
    # entity/faithfulness score the ANSWER TEXT/claims -> content metrics, None under the stub
    # (same honesty gate as answer_contains: never a false-negative against placeholder text).
    entity_precision, entity_recall = (_entity_metrics(q.expected_entities, ans.answer or "")
                                       if assess_content else (None, None))
    return {
        "id": q.id,
        # model-INDEPENDENT (meaningful offline):
        "retrieval_recall": _expected_hit(trace.candidates, exp_docs, exp_pages),
        "citation_accuracy": (cite_hit if answered else None),
        "abstention_correct": (answered == q.answerable),
        "graph_routed": (bool(relations) if is_multihop else None),
        "faithfulness_proxy": (_faithfulness_proxy(ans) if assess_content else None),
        "answer_relevance": (_term_relevance(q.expected_answer_contains, ans.answer or "")
                             if (assess_content and q.expected_answer_contains and answered) else None),
        "entity_precision": entity_precision,
        "entity_recall": entity_recall,
        "latency_ms": latency_ms,
        # answer-content: ONLY assessable with a real LLM (gated to None under the stub, regardless
        # of whether gold fields are populated — these would be false-negatives against stub text).
        "answer_contains": (all(k.lower() in ans_low for k in q.expected_answer_contains)
                            if (assess_content and q.expected_answer_contains and answered) else None),
        "numeric_correct": (_gold_number_present(q.gold_value, ans_low)
                            if (assess_content and q.gold_value and answered) else None),
    }


_RATE_METRIC_KEYS = ["retrieval_recall", "citation_accuracy", "abstention_correct",
                     "graph_routed", "faithfulness_proxy", "answer_contains", "numeric_correct"]
_MEAN_METRIC_KEYS = ["answer_relevance", "entity_precision", "entity_recall", "latency_ms"]
_METRIC_KEYS = [*_RATE_METRIC_KEYS, *_MEAN_METRIC_KEYS]


def _aggregate(rows: list[dict]) -> dict:
    out: dict = {}
    for key in _RATE_METRIC_KEYS:
        vals = [r[key] for r in rows if r[key] is not None]
        out[key] = round(sum(1 for v in vals if v) / len(vals), 3) if vals else None
    for key in _MEAN_METRIC_KEYS:
        vals = [r[key] for r in rows if r[key] is not None]
        out[key] = round(sum(float(v) for v in vals) / len(vals), 3) if vals else None
    return out


def run_eval(questions: list[EvalQuestion], ladder: list | None = None,
             gateway_model: str = "stub") -> dict:
    ladder = ladder or LADDER
    # content metrics are only meaningful against a REAL LLM; suppress them under the stub so the
    # harness never reports a false-negative scored against placeholder text. Anchor on the label
    # PREFIX ("stub", "stub (offline)") so a real model name merely containing "stub" isn't suppressed.
    assess_content = not gateway_model.strip().lower().startswith("stub")
    baselines = {}
    for name, cfg in ladder:
        rows = [_evaluate_question(q, cfg, assess_content) for q in questions]
        agg = _aggregate(rows)
        agg["per_question"] = rows
        baselines[name] = agg
    return {
        "n_questions": len(questions),
        "gateway_model": gateway_model,
        "content_metrics_assessed": assess_content,
        "model_independent": ["retrieval_recall", "citation_accuracy", "abstention_correct",
                              "graph_routed", "latency_ms"],
        "needs_real_llm": ["answer_contains", "numeric_correct", "answer_relevance",
                           "faithfulness_proxy", "entity_precision", "entity_recall"],
        "latency_metric": "latency_ms",
        "baselines": baselines,
    }


def _delta_cell(base, full) -> str:
    if base is None or full is None:
        return "—"
    try:
        d = round(float(full) - float(base), 3)
    except (TypeError, ValueError):
        return "—"
    sign = "+" if d > 0 else ""
    return f"{sign}{d}"


def render_md(report: dict) -> str:
    lines = ["# Eval — baseline ladder", "",
             f"_questions: {report['n_questions']} · gateway: `{report['gateway_model']}`_  ",
             "answer_contains/numeric_correct require a real LLM gateway; the rest are model-independent.", "",
             "| baseline | retrieval_recall | citation_accuracy | abstention_correct | graph_routed | faithfulness_proxy | answer_relevance | entity_recall | latency_ms | answer_contains | numeric_correct |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, agg in report["baselines"].items():
        lines.append(f"| {name} | {agg['retrieval_recall']} | {agg['citation_accuracy']} | "
                     f"{agg['abstention_correct']} | {agg['graph_routed']} | {agg['faithfulness_proxy']} | "
                     f"{agg['answer_relevance']} | {agg['entity_recall']} | {agg['latency_ms']} | "
                     f"{agg['answer_contains']} | {agg['numeric_correct']} |")

    baselines = report.get("baselines", {})
    if "bm25" in baselines and "full" in baselines:
        b, f = baselines["bm25"], baselines["full"]
        lines += ["", "## Прирост full vs bm25 (для презентации)", "",
                  "| metric | bm25 | full | Δ |",
                  "|---|---|---|---|"]
        for key in ("retrieval_recall", "citation_accuracy", "abstention_correct", "graph_routed",
                    "faithfulness_proxy", "answer_relevance", "entity_recall", "answer_contains",
                    "numeric_correct"):
            lines.append(f"| {key} | {b.get(key)} | {f.get(key)} | {_delta_cell(b.get(key), f.get(key))} |")
        if b.get("latency_ms") is not None and f.get("latency_ms") is not None:
            lines.append(f"| latency_ms | {b['latency_ms']} | {f['latency_ms']} | "
                         f"{_delta_cell(b['latency_ms'], f['latency_ms'])} |")
    return "\n".join(lines)


# ── self-contained demo corpus (lets `scripts/eval.sh` print a real ladder offline) ──
_DEMO_DOCS = [
    ("docA", "Пористость коллектора составляет 18 %."),
    ("docB", "В скважине 247 вскрыт пласт БС10; нефтенасыщенность пласта БС10 составляет 0,72."),
]
_DEMO_QUESTIONS = [
    EvalQuestion(id="q_fact", question="Какая пористость коллектора?", expected_pages=[1], qtype="factoid"),
    EvalQuestion(id="q_hop", question="что известно про пласт БС10 и скважину 247?",
                 expected_pages=[1], qtype="multi_hop"),
    EvalQuestion(id="q_abstain", question="какой дебит скважины 999?", answerable=False, doc_ids=["__none__"]),
]


def seed_demo_corpus() -> None:
    from app.schemas.common import BBox
    from app.schemas.parsed import Block, BlockType, ParsedPage
    from app.services.indexing.build import index_parsed_document
    from app.services.parsing.parsed_adapter import build_parsed_document
    for doc_id, text in _DEMO_DOCS:
        b = Block(block_id="b0", page_id="p", page_number=1, type=BlockType.paragraph, text=text,
                  bbox=BBox(x0=1, y0=2, x1=9, y1=8), confidence=0.9, reading_order=0)
        index_parsed_document(build_parsed_document(
            doc_id, [ParsedPage(page_id="p", doc_id=doc_id, page_number=1, width=100, height=100, blocks=[b])]))


def main() -> None:
    """Offline demo run: seed a tiny corpus, run the ladder, print the table, write reports/."""
    import json
    import time

    from app.settings import REPO_ROOT, get_settings

    s = get_settings()
    gateway = "stub (offline)" if s.no_network else f"{s.inference_mode.value} (live LLM)"
    seed_demo_corpus()
    report = run_eval(_DEMO_QUESTIONS, gateway_model=gateway)
    md = render_md(report)
    print(md)

    out_dir = REPO_ROOT / "reports"
    out_dir.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    (out_dir / f"eval_{ts}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    (out_dir / f"eval_{ts}.md").write_text(md)
    print(f"\nwrote reports/eval_{ts}.{{json,md}}")


if __name__ == "__main__":
    main()
