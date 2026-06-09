"""CLI ingest: drive the REAL ingestion pipeline (render -> OCR -> ParsedDocument -> FACTS/graph/
hybrid index) synchronously on one PDF and print a report. Same code path as POST /documents,
just run inline (not enqueued) so a CLI run is deterministic and inspectable.

    uv run --extra ingest python -m app.services.ingest.cli <pdf> [--truth out.txt]

Writes the auto-extracted FACTS to reports/facts_<doc_id>.json for manual gold verification.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def ingest_pdf(pdf_path: str) -> dict:
    from app.schemas.documents import DocStatus, Document
    from app.schemas.jobs import Job, JobStage
    from app.services.facts.store import get_facts_store
    from app.services.graph.store import get_graph_store
    from app.services.ingest import render
    from app.services.ingest.pipeline import run_ingestion
    from app.store import get_store, new_id, sha256_bytes

    store = get_store()
    p = Path(pdf_path)
    data = p.read_bytes()
    doc_id = new_id("doc")
    uri = store.save_blob(doc_id, p.name, data)
    pdf = uri.replace("file://", "")
    doc = Document(doc_id=doc_id, filename=p.name, storage_uri=uri, mime_type="application/pdf",
                   file_size_bytes=len(data), sha256=sha256_bytes(data),
                   page_count=render.page_count(pdf), status=DocStatus.processing)
    store.save_document(doc)
    job = Job(job_id=new_id("job"), doc_id=doc_id, stage=JobStage.queued)
    store.save_job(job)
    payload = {"job_id": job.job_id, "doc_id": doc_id, "pdf_path": pdf,
               "out_dir": str(store.data_dir / "rendered" / doc_id), "fast": False}
    run_ingestion(payload)            # SYNCHRONOUS (not enqueued) — deterministic for a CLI run
    job = store.get_job(job.job_id)
    facts = get_facts_store().lookup(limit=100000)
    return {"doc_id": doc_id, "filename": p.name, "status": job.stage.value,
            "pages": doc.page_count, "rendered": job.rendered_pages, "error": job.error,
            "n_facts": len(facts), "facts": [f.model_dump() for f in facts],
            "graph": get_graph_store().counts()}


def dump_ground_truth(pdf_path: str, out_path: str) -> int:
    """Born-digital text layer = ground truth to check OCR/FACTS against (page-tagged)."""
    import fitz  # type: ignore

    d = fitz.open(pdf_path)
    parts = [f"\n===== PDF PAGE {i + 1} =====\n{d[i].get_text()}" for i in range(d.page_count)]
    Path(out_path).write_text("".join(parts), encoding="utf-8")
    return d.page_count


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print("usage: python -m app.services.ingest.cli <pdf> [--truth <out.txt>]")
        raise SystemExit(2)
    pdf = args[0]
    truth = None
    if "--truth" in args:
        truth = args[args.index("--truth") + 1]

    from app.settings import REPO_ROOT

    report = ingest_pdf(pdf)
    reports_dir = REPO_ROOT / "reports"
    reports_dir.mkdir(exist_ok=True)
    (reports_dir / f"facts_{report['doc_id']}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if truth:
        n = dump_ground_truth(pdf, truth)
        print(f"ground truth: {n} pages -> {truth}")

    print(f"\ndoc_id={report['doc_id']}  status={report['status']}  "
          f"pages={report['pages']}  rendered={report['rendered']}  error={report['error']}")
    print(f"FACTS extracted: {report['n_facts']}   graph: {report['graph']}")
    print("\nsample FACTS (parameter | entity | value unit | pdf_page | bbox?):")
    for f in report["facts"][:25]:
        bb = "bbox" if f.get("bbox") else "NO-bbox"
        print(f"  {f['parameter']!r:22} | {f['entity']!r:26} | {f['value']} {f.get('unit') or ''} "
              f"| p{f['page_number']} | {bb} | «{(f['source_text'] or '')[:60]}»")
    print(f"\nfull facts -> reports/facts_{report['doc_id']}.json")


if __name__ == "__main__":
    main()
