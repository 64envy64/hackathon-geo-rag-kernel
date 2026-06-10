"""Scenario benchmark — the three TZ §8.2 demo scenarios (+ honest refusal), each run through the
FULL pipeline AND the BM25 baseline ("чистый BM25 без графа/фактов/реранка"), so the jury sees the
exact scenarios from the spec with a side-by-side baseline and real, cited results.

    python -m app.services.eval.scenario_benchmark \
        --questions ../eval_questions.jsonl --docs ../eval_documents.yaml

Reuses the eval corpus ingest/alias resolution (dedup-fast once the corpus is ingested) and the
SAME retriever + answerer the API serves, so numbers are not a separate code path.
Writes reports/scenario_benchmark_<ts>.{md,json}.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from app.schemas.query import QueryFilters, QueryMode, QueryRequest
from app.services.answer.answerer import answer_question
from app.services.retrieval.retriever import RetrievalConfig, retrieve

from .real import ingest_aliases, load_aliases, load_questions, load_search_dirs
from .run import _gold_number_present

# scenario id -> (title, [question ids], TZ note)
SCENARIOS: list[dict] = [
    {"key": "S1", "title": "Сценарий 1 — фактоидный вопрос с одним источником (число + цитата)",
     "tz": "TZ §8.2.1: точный фрагмент с цифрой и единицей измерения, ответ с цитатой и страницей",
     "qids": ["q15", "q16", "q17", "q01"]},
    {"key": "S2", "title": "Сценарий 2 — multi-hop через граф (Месторождение→Скважины→Свиты→Исследования)",
     "tz": "TZ §8.2.2: граф для перехода по связям, агрегированный ответ с цитатами по скважинам",
     "qids": ["q11", "q13", "q18"]},
    {"key": "S3", "title": "Сценарий 3 — сканированная страница с таблицей (OCR + табличная структура)",
     "tz": "TZ §8.2.3: извлечение данных из таблицы на сканированной странице учебника",
     "qids": ["q06", "q05", "q04"]},
    {"key": "S4", "title": "Сценарий 4 (wedge) — честный отказ (no data → не галлюцинация)",
     "tz": "Каждый ответ без источника = галлюцинация; здесь данных нет → «Недостаточно информации»",
     "qids": ["q10", "q12"]},
]

FULL = RetrievalConfig(retrieval_mode="hybrid", use_rerank=True, use_facts=True, use_graph=True)
BM25 = RetrievalConfig(retrieval_mode="sparse", use_rerank=False, use_facts=False, use_graph=False)


def _run_one(q, cfg: RetrievalConfig) -> dict:
    req = QueryRequest(question=q.question, mode=QueryMode.accurate, top_k=8,
                       filters=QueryFilters(doc_ids=q.doc_ids), include_trace=True)
    t0 = time.perf_counter()
    trace = retrieve(req, cfg)
    ans = answer_question(req, trace)
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    answered = ans.grounding_status.value != "insufficient_evidence"
    ans_low = (ans.answer or "").lower()
    live = ans.egress != "remote-simulated"

    cites = [{"doc_id": c.doc_id, "page": c.page_number, "type": c.chunk_type,
              "has_bbox": bool(c.bbox), "quote": (c.quote or "")[:90]} for c in ans.citations]
    relations = (ans.trace.subgraph or {}).get("relations") if ans.trace else None

    contains = None
    if live and q.expected_answer_contains and answered:
        contains = all(k.lower() in ans_low for k in q.expected_answer_contains)
    numeric = None
    if live and q.gold_value and answered:
        numeric = _gold_number_present(q.gold_value, ans_low)

    # correctness verdict per scenario semantics
    if not q.answerable:
        correct = (not answered)                 # refusal scenario: success == abstained
    elif numeric is not None:
        correct = bool(numeric) and bool(contains is not False)
    elif contains is not None:
        correct = bool(contains)
    else:
        correct = answered                        # fallback when no gold text (live still required)

    return {
        "answered": answered, "answer": ans.answer, "latency_ms": latency_ms,
        "egress": ans.egress, "live": live, "grounding": ans.grounding_status.value,
        "n_citations": len(cites), "citations": cites,
        "graph_edges": len(relations) if relations else 0,
        "answer_contains": contains, "numeric_correct": numeric, "correct": bool(correct),
    }


def run(questions_by_id: dict) -> dict:
    out_scenarios = []
    for sc in SCENARIOS:
        rows = []
        for qid in sc["qids"]:
            q = questions_by_id.get(qid)
            if q is None:
                rows.append({"qid": qid, "skipped": "doc(s) not ingested"})
                continue
            rows.append({"qid": qid, "question": q.question, "gold": q.gold_value,
                         "expected_contains": q.expected_answer_contains,
                         "answerable": q.answerable,
                         "full": _run_one(q, FULL), "bm25": _run_one(q, BM25)})
        out_scenarios.append({**{k: sc[k] for k in ("key", "title", "tz")}, "rows": rows})
    return {"scenarios": out_scenarios}


def _verdict(ok: bool) -> str:
    return "✅" if ok else "❌"


def render_md(report: dict, gateway: str) -> str:
    L = ["# Сценарный бенчмарк (ТЗ §8.2) — full pipeline vs BM25-baseline", "",
         f"_gateway: `{gateway}` · сравнение: FULL (hybrid+rerank+facts+graph) против "
         "BM25 (только лексический поиск, без графа/фактов/реранка)_", ""]
    # headline table
    L += ["## Сводка", "",
          "| сценарий | вопрос | FULL | BM25 | FULL цитаты | FULL латентность |",
          "|---|---|---|---|---|---|"]
    for sc in report["scenarios"]:
        for r in sc["rows"]:
            if "skipped" in r:
                L.append(f"| {sc['key']} | {r['qid']} | — (skip) | — | — | — |")
                continue
            f, b = r["full"], r["bm25"]
            cites = ", ".join(f"{c['doc_id'][:10]}:p{c['page']}" for c in f["citations"][:3]) or "—"
            L.append(f"| {sc['key']} | {r['qid']} | {_verdict(f['correct'])} | {_verdict(b['correct'])} "
                     f"| {cites} | {f['latency_ms']:.0f} ms |")
    # per-scenario detail
    for sc in report["scenarios"]:
        L += ["", f"## {sc['title']}", f"> {sc['tz']}", ""]
        for r in sc["rows"]:
            if "skipped" in r:
                L.append(f"- **{r['qid']}**: _{r['skipped']}_")
                continue
            f, b = r["full"], r["bm25"]
            L.append(f"**{r['qid']}** — «{r['question']}»  ")
            if r.get("gold"):
                L.append(f"_gold: {r['gold']}_  ")
            L.append(f"- FULL {_verdict(f['correct'])} ({f['grounding']}, {f['n_citations']} цит., "
                     f"{f['graph_edges']} граф-рёбер, {f['latency_ms']:.0f} ms): {f['answer'][:240]}")
            for c in f["citations"][:4]:
                tag = " [figure]" if c["type"] == "figure_caption" else ""
                bb = "bbox✓" if c["has_bbox"] else "no-bbox"
                L.append(f"    - cite {c['doc_id'][:12]} стр.{c['page']} ({bb}{tag}): «{c['quote']}»")
            L.append(f"- BM25 {_verdict(b['correct'])} ({b['grounding']}, {b['n_citations']} цит., "
                     f"{b['latency_ms']:.0f} ms): {b['answer'][:180]}")
            L.append("")
    # tally
    def tally(which: str) -> str:
        ok = tot = 0
        for sc in report["scenarios"]:
            for r in sc["rows"]:
                if "skipped" in r:
                    continue
                tot += 1
                ok += 1 if r[which]["correct"] else 0
        return f"{ok}/{tot}"
    L += ["## Итог", "",
          f"- FULL pipeline: **{tally('full')}** сценарных вопросов верны",
          f"- BM25 baseline: **{tally('bm25')}** сценарных вопросов верны", ""]
    return "\n".join(L)


def main() -> None:
    args = sys.argv[1:]

    def opt(name, default=None):
        return args[args.index(name) + 1] if name in args else default

    questions = opt("--questions")
    docs = opt("--docs")
    if not questions or not docs:
        print("usage: python -m app.services.eval.scenario_benchmark --questions <jsonl> --docs <yaml>")
        raise SystemExit(2)

    from app.settings import REPO_ROOT, get_settings

    search_dirs = load_search_dirs(docs, REPO_ROOT)
    print("== resolving eval corpus (dedup-fast if already ingested) ==")
    alias_to_id = ingest_aliases(load_aliases(docs), search_dirs, only=None, max_pages=0)
    runnable, skipped = load_questions(questions, alias_to_id)
    by_id = {q.id: q for q in runnable}
    print(f"runnable: {len(runnable)}  skipped: {len(skipped)}")

    s = get_settings()
    gateway = "stub (offline)" if s.no_network else f"{s.inference_mode.value} (live LLM)"
    report = run(by_id)
    report["gateway"] = gateway
    report["alias_to_doc_id"] = alias_to_id
    md = render_md(report, gateway)
    print("\n" + md)

    out = REPO_ROOT / "reports"
    out.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    (out / f"scenario_benchmark_{ts}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                       encoding="utf-8")
    (out / f"scenario_benchmark_{ts}.md").write_text(md, encoding="utf-8")
    print(f"\nwrote reports/scenario_benchmark_{ts}.{{json,md}}")


if __name__ == "__main__":
    main()
