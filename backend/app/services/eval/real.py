"""Real eval: run the baseline ladder over the prepared eval set (eval_questions.jsonl +
eval_documents.yaml) on ACTUALLY ingested documents — not the toy demo corpus.

    uv run --extra ingest python -m app.services.eval.real \
        --questions ../eval_questions.jsonl --docs ../eval_documents.yaml \
        [--only REPORT,A] [--max-pages N] [--limit N] [--baselines full]

Aliases (A/B/REPORT) resolve to real doc_ids after ingest; questions whose docs were not ingested
are SKIPPED and reported (so a partial run on just the field report is honest, not silently wrong).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .run import LADDER, EvalQuestion, render_md, run_eval


def load_aliases(docs_yaml: str) -> dict:
    import yaml
    data = yaml.safe_load(Path(docs_yaml).read_text(encoding="utf-8")) or {}
    return data.get("documents", {})


def load_search_dirs(docs_yaml: str, repo_root: Path) -> list[Path]:
    """Corpus lookup dirs from eval_documents.yaml + sane defaults."""
    import yaml
    data = yaml.safe_load(Path(docs_yaml).read_text(encoding="utf-8")) or {}
    seen: set[str] = set()
    out: list[Path] = []

    def add(path: Path) -> None:
        resolved = path.resolve()
        key = str(resolved)
        if key not in seen:
            seen.add(key)
            out.append(resolved)

    for raw in data.get("search_dirs", []):
        p = Path(raw)
        add(p if p.is_absolute() else (repo_root / raw))
    for extra in ("data/corpus", "data/samples", ".", ".."):
        add((repo_root / extra).resolve())
    add(repo_root.parent)
    add(Path(docs_yaml).parent)
    add(Path.cwd())
    return out


def _locate(filename: str | None, search_dirs: list[Path]) -> Path | None:
    if not filename:
        return None
    for d in search_dirs:
        p = (d / filename)
        if p.exists():
            return p
    return None


def ingest_aliases(aliases: dict, search_dirs: list[Path], only: set[str] | None,
                   max_pages: int) -> dict[str, str]:
    """Ingest each alias's file (if found) -> {alias: doc_id}. Honors --only and --max-pages."""
    from app.services.ingest.cli import ingest_pdf
    from app.settings import get_settings

    if max_pages:
        get_settings().render_max_pages = max_pages   # cap OCR for a quick run
    resolved: dict[str, str] = {}
    for alias, meta in aliases.items():
        if only and alias not in only:
            continue
        path = _locate((meta or {}).get("filename"), search_dirs)
        if path is None:
            print(f"  [skip] alias {alias}: file not found ({(meta or {}).get('filename')})")
            continue
        print(f"  [ingest] {alias} <- {path.name} ...", flush=True)
        rep = ingest_pdf(str(path))
        resolved[alias] = rep["doc_id"]
        print(f"           doc_id={rep['doc_id']} pages={rep['pages']} facts={rep['n_facts']} graph={rep['graph']}")
    return resolved


def _expected_doc_ids(expected_doc, alias_to_id: dict[str, str]) -> list[str]:
    if not expected_doc:
        return []
    aliases = [a.strip() for a in str(expected_doc).replace("+", ",").split(",") if a.strip()]
    return [alias_to_id[a] for a in aliases if a in alias_to_id]


def load_questions(questions_jsonl: str, alias_to_id: dict[str, str]) -> tuple[list[EvalQuestion], list[dict]]:
    """Returns (runnable questions, skipped[{id, reason}]). A question is runnable when every doc it
    needs is ingested (or it needs none — abstention questions always run)."""
    runnable, skipped = [], []
    for line in Path(questions_jsonl).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        o = json.loads(line)
        exp = o.get("expected_doc")
        needed = [a.strip() for a in str(exp or "").replace("+", ",").split(",") if a.strip()]
        missing = [a for a in needed if a not in alias_to_id]
        if missing:
            skipped.append({"id": o["id"], "reason": f"docs not ingested: {missing}"})
            continue
        gold_docs = _expected_doc_ids(exp, alias_to_id)
        runnable.append(EvalQuestion(
            id=o["id"], question=o["question"], qtype=o.get("type", "factoid"),
            expected_pages=o.get("expected_pages", []) or [],
            expected_answer_contains=o.get("expected_answer_contains", []) or [],
            answerable=bool(o.get("answerable", True)),
            requires_report=bool(o.get("requires_report", False)),
            # gold docs feed DOC-AWARE recall/citation; retrieval stays OPEN-CORPUS by default
            # (closed_book() narrows the filter explicitly — otherwise recall is inflated).
            expected_doc_ids=gold_docs,
            gold_value=o.get("gold_value"),
            expected_entities=o.get("expected_entities", []) or [],
        ))
    return runnable, skipped


def closed_book(questions: list[EvalQuestion]) -> list[EvalQuestion]:
    """Opt-in ablation: restrict retrieval to each question's gold doc(s). NOT the default —
    open-corpus is the honest setting; this exists to measure the in-document ceiling."""
    for q in questions:
        q.doc_ids = list(q.expected_doc_ids)
    return questions


def apply_limit(runnable: list[EvalQuestion], skipped: list[dict], limit: int) -> tuple[list[EvalQuestion], list[dict]]:
    if limit <= 0 or len(runnable) <= limit:
        return runnable, skipped
    limited = runnable[limit:]
    return runnable[:limit], [
        *skipped,
        *[{"id": q.id, "reason": f"limited by --limit {limit}"} for q in limited],
    ]


def select_ladder(names_csv: str):
    names = [n.strip() for n in names_csv.split(",") if n.strip()]
    if not names:
        return None
    known = {name: cfg for name, cfg in LADDER}
    missing = [name for name in names if name not in known]
    if missing:
        raise ValueError(f"unknown baselines {missing}; expected one of {list(known)}")
    return [(name, known[name]) for name in names]


def main() -> None:
    args = sys.argv[1:]

    def opt(name, default=None):
        return args[args.index(name) + 1] if name in args else default

    questions = opt("--questions")
    docs = opt("--docs")
    if not questions or not docs:
        print("usage: python -m app.services.eval.real --questions <jsonl> --docs <yaml> "
              "[--only A,B,REPORT] [--max-pages N] [--limit N] [--baselines full] [--closed-book]")
        raise SystemExit(2)
    only = set(opt("--only", "").split(",")) - {""} or None
    max_pages = int(opt("--max-pages", "0"))
    limit = int(opt("--limit", "0"))
    ladder = select_ladder(opt("--baselines", ""))
    use_closed_book = "--closed-book" in args

    from app.settings import REPO_ROOT, get_settings

    qpath, dpath = Path(questions), Path(docs)
    search_dirs = load_search_dirs(str(dpath), REPO_ROOT)

    print("== ingesting eval corpus ==")
    aliases = load_aliases(str(dpath))
    alias_to_id = ingest_aliases(aliases, search_dirs, only, max_pages)
    runnable, skipped = load_questions(str(qpath), alias_to_id)
    if use_closed_book:
        runnable = closed_book(runnable)
    runnable, skipped = apply_limit(runnable, skipped, limit)
    print(f"\nrunnable questions: {len(runnable)}  skipped: {len(skipped)}")
    for s in skipped:
        print(f"  [skip] {s['id']}: {s['reason']}")
    if not runnable:
        print("no runnable questions (ingest at least one referenced doc with --only)")
        raise SystemExit(1)

    s = get_settings()
    gateway = "stub (offline)" if s.no_network else f"{s.inference_mode.value} (live LLM)"
    report = run_eval(runnable, ladder=ladder, gateway_model=gateway)
    report["skipped"] = skipped
    report["alias_to_doc_id"] = alias_to_id
    report["retrieval_corpus"] = "closed-book (gold-doc filter)" if use_closed_book else "open-corpus"
    md = render_md(report)
    print("\n" + md)

    import time
    out = REPO_ROOT / "reports"
    out.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    (out / f"eval_real_{ts}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / f"eval_real_{ts}.md").write_text(md, encoding="utf-8")
    print(f"\nwrote reports/eval_real_{ts}.{{json,md}}")


if __name__ == "__main__":
    main()
