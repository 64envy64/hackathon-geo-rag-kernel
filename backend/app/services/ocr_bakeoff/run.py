"""OCR bake-off runner. Reproducible:  python -m app.services.ocr_bakeoff.run

Picks a primary engine BY NUMBER (mean CER) but only among engines that pass HARD GATES:
operational, no repetition/loop failures, produces usable bbox, stable (no per-page errors).
A great CER does NOT make a looping or bbox-less engine primary.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import yaml

from app.settings import REPO_ROOT

from .engines import ALL_ENGINES, BaseEngine
from . import metrics as M

ImageFor = Callable[[dict], str | None]
GoldFor = Callable[[str], str | None]

FIGURE_VLM_ENGINES = {"openrouter-vlm", "gemma3-vlm"}
TABLE_FORMULA_ENGINES = {"tesseract-table", "docling", "paddleocr-vl", "mineru2.5", "deepseek-ocr-2"}
TEXT_OCR_EXCLUDED_ENGINES = FIGURE_VLM_ENGINES | {"tesseract-table", "paddleocr-vl", "mineru2.5",
                                                  "deepseek-ocr-2"}
TABLE_FORMULA_TAGS = {"table", "formula", "numeric_table", "merged_cells"}


def evaluate(engines: list[BaseEngine], pages: list[dict],
             image_for: ImageFor, gold_for: GoldFor) -> dict:
    """Pure core — no filesystem/pymupdf required (testable with fakes)."""
    per_engine: dict[str, dict] = {}

    for eng in engines:
        ok, reason = eng.availability()
        summary = {
            "engine": eng.name, "operational": ok, "unavailable_reason": reason,
            "model_revision": eng.model_revision() if ok else "n/a",
            "pages": [], "errors": 0, "repetition_failures": 0,
            "cer_values": [], "number_rates": [], "term_rates": [],
            "formula_scores": [], "table_scores": [], "latencies": [],
            "bbox_granularities": set(),
        }
        if ok:
            for page in pages:
                tags = set(page.get("risk_tags", []))
                if eng.name in FIGURE_VLM_ENGINES and "figure" not in set(page.get("risk_tags", [])):
                    continue
                if eng.name in TABLE_FORMULA_ENGINES and not (tags & TABLE_FORMULA_TAGS):
                    continue
                img = image_for(page)
                if not img:
                    continue
                res = eng.run(img)
                gold = gold_for(page["id"])
                rep_fail = M.repetition_failed(res.text)
                rec = {
                    "page_id": page["id"], "latency_ms": res.latency_ms,
                    "error": res.error, "repetition_ratio": round(M.repetition_ratio(res.text), 3),
                    "repetition_failed": rep_fail,
                    "chars": len(res.text or ""),
                    "bbox_granularities": sorted(res.bbox_granularities()),
                    "cer": None, "number_match": None, "term_match": None,
                    "formula_score": None, "table_score": None,
                }
                if res.error:
                    summary["errors"] += 1
                if rep_fail:
                    summary["repetition_failures"] += 1
                summary["latencies"].append(res.latency_ms)
                summary["bbox_granularities"] |= res.bbox_granularities()
                if gold:
                    c = M.cer(gold, res.text)
                    rec["cer"] = round(c, 4)
                    summary["cer_values"].append(c)
                if page.get("expected_numbers"):
                    r, missed = M.number_match(res.text, page["expected_numbers"])
                    rec["number_match"] = round(r, 3)
                    rec["numbers_missed"] = missed
                    summary["number_rates"].append(r)
                if page.get("expected_terms"):
                    r, missed = M.term_match(res.text, page["expected_terms"])
                    rec["term_match"] = round(r, 3)
                    rec["terms_missed"] = missed
                    summary["term_rates"].append(r)
                if page.get("expected_formula"):
                    s = M.formula_preservation(res.text, res.markdown)
                    rec["formula_score"] = s
                    summary["formula_scores"].append(s)
                if page.get("expected_table"):
                    s = M.table_preservation(res.markdown, res.tables)
                    rec["table_score"] = s
                    summary["table_scores"].append(s)
                summary["pages"].append(rec)

        # aggregates
        def mean(xs):
            return round(sum(xs) / len(xs), 4) if xs else None
        summary["mean_cer"] = mean(summary["cer_values"])
        summary["gold_pages"] = len(summary["cer_values"])
        summary["number_match_rate"] = mean(summary["number_rates"])
        summary["term_match_rate"] = mean(summary["term_rates"])
        summary["formula_score"] = mean(summary["formula_scores"])
        summary["table_score"] = mean(summary["table_scores"])
        summary["mean_latency_ms"] = mean(summary["latencies"])
        summary["bbox_availability"] = M.bbox_availability(summary["bbox_granularities"])
        summary["bbox_granularities"] = sorted(summary["bbox_granularities"])

        # HARD GATES
        # 'cell' is finer/more useful than block — only a page-ONLY engine is unusable.
        usable_bbox = bool({"block", "line", "table", "row", "cell"} & set(summary["bbox_granularities"]))
        pages_run = len(summary["pages"])
        gates = {
            "operational": ok and pages_run > 0,
            "stable_no_errors": summary["errors"] == 0,
            "no_repetition": summary["repetition_failures"] == 0,
            "usable_bbox": usable_bbox,
        }
        summary["gates"] = gates
        summary["passes_gates"] = all(gates.values())
        per_engine[eng.name] = summary

    # MULTI-PRIMARY / task-specific routing. Tables, formulas and figures need NOT come
    # through one engine — the real system routes per content type.
    gate_passers = [s for s in per_engine.values() if s["passes_gates"]]
    routes: dict[str, dict] = {}

    # text_ocr — general text, decided by CER (needs human gold).
    text_candidates = [s for s in gate_passers if s["engine"] not in TEXT_OCR_EXCLUDED_ENGINES]
    eng, why = _rank_by_cer(text_candidates)
    routes["text_ocr"] = {"engine": eng, "reason": why}

    # table_formula — MUST demonstrate table/formula structure (gold-free signal).
    tf = [s for s in gate_passers if (s["table_score"] or 0) > 0 or (s["formula_score"] or 0) > 0]
    if tf:
        tf.sort(key=lambda s: (-((s["table_score"] or 0) + (s["formula_score"] or 0)),
                               s["mean_cer"] if s["mean_cer"] is not None else 1.0,
                               s["mean_latency_ms"] or 1e9))
        best = (tf[0]["table_score"] or 0) + (tf[0]["formula_score"] or 0)
        routes["table_formula"] = {"engine": tf[0]["engine"],
                                   "reason": f"highest table+formula preservation ({best:.2f}) among gate-passers"}
    else:
        routes["table_formula"] = {"engine": None,
                                   "reason": "no gate-passing engine demonstrated table/formula structure (score>0) — "
                                             "a text-only engine like Tesseract must NOT win this route"}

    # figure_vlm — must be a VLM-capable engine. Text OCR engines can win `text_ocr`, but
    # must not be promoted into the figure-description route just because captions matched.
    fc = [s for s in gate_passers if s["engine"] in FIGURE_VLM_ENGINES]
    if fc:
        fc.sort(key=lambda s: (-(s["term_match_rate"] or 0), s["mean_latency_ms"] or 1e9))
        routes["figure_vlm"] = {"engine": fc[0]["engine"],
                                "reason": f"best VLM figure-description candidate "
                                          f"(term-match={fc[0]['term_match_rate']}) among gate-passers"}
    else:
        routes["figure_vlm"] = {"engine": None,
                                "reason": "no gate-passing VLM engine available for figure descriptions"}

    return {"routes": routes, "primary_text_ocr": routes["text_ocr"]["engine"], "engines": per_engine}


def _rank_by_cer(cands: list[dict]) -> tuple[str | None, str]:
    """Decide a CER-ranked route; fallback to term/number match when gold is absent."""
    withgold = [c for c in cands if c["mean_cer"] is not None]
    if withgold:
        withgold.sort(key=lambda s: (s["mean_cer"], -(s["number_match_rate"] or 0), s["mean_latency_ms"] or 1e9))
        return withgold[0]["engine"], (f"lowest mean CER {withgold[0]['mean_cer']} among "
                                       f"{len(withgold)} gold-scored gate-passer(s)")
    if cands:
        cands.sort(key=lambda s: (-(s["term_match_rate"] or 0), -(s["number_match_rate"] or 0),
                                  s["mean_latency_ms"] or 1e9))
        eng = cands[0]["engine"]
        return eng, (f"no human gold for CER; fallback term/number match among {len(cands)} gate-passer(s)")
    return None, "no gate-passing text OCR engines"


def sync_routes_yaml(report: dict, *, disable_figure_vlm: bool = False) -> dict[str, str | None]:
    """Write bake-off winners into ocr_routes.yaml (+ fast eval profile). Returns written map."""
    routes = report.get("routes", {})
    chosen: dict[str, str | None] = {
        "text_ocr": routes.get("text_ocr", {}).get("engine"),
        "table_formula": routes.get("table_formula", {}).get("engine"),
        "figure_vlm": None if disable_figure_vlm else routes.get("figure_vlm", {}).get("engine"),
    }
    header = (
        "# AUTO-GENERATED by app.services.ocr_bakeoff.run — do not hand-edit without re-running bakeoff.\n"
        "# Regenerate: bash scripts/bakeoff.sh  (or scripts/bakeoff_docker.sh on Windows without Tesseract)\n"
    )
    body = yaml.safe_dump(chosen, allow_unicode=True, sort_keys=False, default_flow_style=False)
    full = REPO_ROOT / "data" / "ocr_routes.yaml"
    eval_path = REPO_ROOT / "data" / "ocr_routes_eval.yaml"
    full.write_text(header + body, encoding="utf-8")
    eval_map = dict(chosen)
    eval_map["figure_vlm"] = None
    eval_body = yaml.safe_dump(eval_map, allow_unicode=True, sort_keys=False, default_flow_style=False)
    eval_header = header + "# Eval/demo profile: figure_vlm disabled for fast bulk ingest.\n"
    eval_path.write_text(eval_header + eval_body, encoding="utf-8")
    return chosen


# ── real wiring (filesystem + pymupdf) ───────────────────────────────────────
def _data_dir() -> Path:
    return REPO_ROOT / "data"


def _corpus_search_dirs(corpus: dict) -> list[Path]:
    """Resolve manifest search_dirs relative to repo root (kernel/)."""
    dirs: list[Path] = []
    for raw in corpus.get("search_dirs", []):
        p = Path(raw)
        dirs.append(p if p.is_absolute() else (REPO_ROOT / raw))
    # Always probe standard corpus layout (fetch_corpus.sh).
    for extra in ("data/corpus", "data/samples", "..", "../.."):
        cand = (REPO_ROOT / extra).resolve()
        if cand not in dirs:
            dirs.append(cand)
    return dirs


def _resolve_pdf(corpus: dict, doc: str) -> Path | None:
    spec = corpus["docs"][doc]
    for base in _corpus_search_dirs(corpus):
        p = (base / spec["filename"]).resolve()
        if p.exists():
            return p
    return None


def _render(manifest: dict, out_dir: Path) -> dict[str, str]:
    import fitz  # type: ignore
    out_dir.mkdir(parents=True, exist_ok=True)
    dpi = manifest.get("render", {}).get("dpi", 216)
    zoom = dpi / 72.0
    corpus = manifest["corpus"]
    images: dict[str, str] = {}
    opened: dict[str, object] = {}
    for page in manifest["pages"]:
        doc = page["doc"]
        if doc not in opened:
            pdf = _resolve_pdf(corpus, doc)
            opened[doc] = fitz.open(str(pdf)) if pdf else None
        d = opened[doc]
        if d is None:
            continue
        idx = page["pdf_page"] - 1
        if idx < 0 or idx >= d.page_count:
            continue
        outp = out_dir / f"{page['id']}.png"
        d[idx].get_pixmap(matrix=fitz.Matrix(zoom, zoom)).save(str(outp))
        images[page["id"]] = str(outp)
    return images


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="OCR bake-off (CER + hard gates) → reports/ + optional route sync")
    ap.add_argument("--write-routes", action=argparse.BooleanOptionalAction, default=True,
                    help="sync winners to data/ocr_routes.yaml and data/ocr_routes_eval.yaml (default: on)")
    ap.add_argument("--no-figure-vlm-in-routes", action="store_true",
                    help="write figure_vlm: null into ocr_routes.yaml (eval-fast profile only in eval yaml)")
    args = ap.parse_args()

    manifest = yaml.safe_load((_data_dir() / "eval" / "ocr_pages.yaml").read_text(encoding="utf-8"))
    rendered_dir = _data_dir() / "eval" / "ocr_pages_rendered"
    gold_dir = _data_dir() / "eval" / "ocr_gold"

    images = _render(manifest, rendered_dir)
    if not images:
        missing = []
        for doc_id, spec in manifest.get("corpus", {}).get("docs", {}).items():
            if _resolve_pdf(manifest["corpus"], doc_id) is None:
                missing.append(spec.get("filename", doc_id))
        print("ERROR: no pages rendered — PDF corpus missing.", flush=True)
        if missing:
            print("  missing files:", ", ".join(missing), flush=True)
            print("  run: bash scripts/fetch_corpus.sh && bash scripts/fetch_samples.sh", flush=True)
        return 1

    def image_for(page: dict) -> str | None:
        return images.get(page["id"])

    def gold_for(page_id: str) -> str | None:
        f = gold_dir / f"{page_id}.txt"
        if f.exists():
            t = f.read_text(encoding="utf-8").strip()
            return t or None
        return None

    engines = [E() for E in ALL_ENGINES]
    report = evaluate(engines, manifest["pages"], image_for, gold_for)
    report["rendered_pages"] = len(images)
    report["generated_at"] = datetime.now(timezone.utc).isoformat()

    reports_dir = REPO_ROOT / "reports"
    reports_dir.mkdir(exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (reports_dir / f"ocr_bakeoff_{ts}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md = render_md(report)
    (reports_dir / f"ocr_bakeoff_{ts}.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"\nReports written to reports/ocr_bakeoff_{ts}.json|.md")

    if args.write_routes:
        chosen = sync_routes_yaml(report, disable_figure_vlm=args.no_figure_vlm_in_routes)
        print("\nSynced routes -> data/ocr_routes.yaml, data/ocr_routes_eval.yaml (figure_vlm=null)")
        for route, eng in chosen.items():
            print(f"  {route}: {eng!r}")
        if not any(chosen.values()):
            print("WARNING: all routes are None — install Tesseract or run scripts/bakeoff_docker.sh")
            return 1
    return 0


def render_md(report: dict) -> str:
    lines = ["# OCR bake-off report", "", f"_generated: {report.get('generated_at','')}_  "
             f"rendered pages: {report.get('rendered_pages','?')}", ""]
    lines.append("## Routes (multi-primary — tables/formulas/figures need not share one engine)")
    for route, sel in report["routes"].items():
        lines.append(f"- **{route}**: `{sel['engine']}` — {sel['reason']}")
    lines.append("")
    lines.append("| engine | operational | gates | mean CER | gold pp | num-match | term-match | "
                 "formula | table | bbox | rep-fails | lat ms |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in report["engines"].values():
        gate = "✅" if s["passes_gates"] else "❌"
        op = "✅" if s["operational"] else f"❌ ({s['unavailable_reason']})"
        lines.append(
            f"| {s['engine']} | {op} | {gate} | {s['mean_cer']} | {s['gold_pages']} | "
            f"{s['number_match_rate']} | {s['term_match_rate']} | {s['formula_score']} | {s['table_score']} | "
            f"{','.join(s['bbox_granularities']) or '—'} | {s['repetition_failures']} | "
            f"{s['mean_latency_ms']} |")
    lines += ["", "## Hard gates per engine"]
    for s in report["engines"].values():
        lines.append(f"- **{s['engine']}**: {s['gates']}")
    lines += ["", "_CER requires human gold (data/eval/ocr_gold/). The table_formula route is "
              "gated on demonstrated structure (a text-only engine cannot win it); figure_vlm is "
              "the VLM role, decided separately._"]
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
