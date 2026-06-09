"""Ingestion pipeline orchestration. Takes a SERIALIZABLE dict payload (broker-ready) and
reopens the store itself. Engine-AGNOSTIC downstream:

    render -> OCR(any available engine) -> ParsedDocument -> chunks -> hybrid index

When no OCR engine is installed, render still runs and the downstream stages are skipped with
a clear warning (the system stays honest, never fabricates chunks). FAST_INGESTION_MODE /
RENDER_MAX_PAGES cap how many pages are OCR'd inline.
"""
from __future__ import annotations

from pathlib import Path

from app.logging_config import get_logger
from app.schemas.documents import DocStatus
from app.schemas.jobs import JobEvent, JobStage
from app.services.indexing.build import index_parsed_document
from app.services.parsing.parsed_adapter import build_parsed_document, parsed_page
from app.settings import get_settings
from app.store import get_store

from . import render

log = get_logger("ingest")


def _resolve_routes() -> dict:
    """Resolve {route: engine} from ocr_routes.yaml (the approved bake-off decision).
    Honors the multi-primary result instead of always using one engine. Only operational
    engines are kept."""
    import yaml

    from app.settings import REPO_ROOT, get_settings
    from app.services.ocr_bakeoff.engines import first_operational_engine, get_engine_by_name

    cfg = {}
    path = (REPO_ROOT / get_settings().ocr_routes_path)
    if path.exists():
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    routes: dict = {}
    defaults = {"text_ocr": "auto", "table_formula": None, "figure_vlm": None}
    for route in ("text_ocr", "table_formula", "figure_vlm"):
        val = cfg.get(route, defaults[route])
        if val in (None, "none", "null", ""):
            continue
        eng = first_operational_engine() if val == "auto" else get_engine_by_name(val)
        if eng is not None and eng.availability()[0]:
            routes[route] = eng
    return routes


def run_ingestion(payload: dict) -> None:
    store = get_store()
    s = get_settings()
    job = store.get_job(payload["job_id"])
    if job is None:
        log.error("ingest_no_job", job_id=payload.get("job_id"))
        return
    doc = store.get_document(payload["doc_id"])
    pdf_path = payload["pdf_path"]
    out_dir = payload["out_dir"]
    job.fast_ingestion = bool(payload.get("fast", s.fast_ingestion_mode))

    try:
        n = render.page_count(pdf_path)

        # ── RENDER (real) ──
        job.stage = JobStage.render
        store.save_job(job)
        limit = s.render_max_pages
        page_idxs = list(range(n if not limit else min(n, limit)))
        saved = render.render_pages(pdf_path, out_dir, page_idxs)
        job.rendered_dir = out_dir
        job.rendered_pages = len(saved)
        job.events.append(JobEvent(stage=JobStage.render, page=len(saved), pages_total=n, progress=0.15,
                                   message=f"rendered {len(saved)}/{n} стр. -> {out_dir}"))
        store.save_job(job)

        routes = _resolve_routes()
        if not routes or not saved:
            job.warnings.append("no OCR engine available — downstream (OCR/chunk/index) skipped")
            _stub_stages(job, store)
        else:
            _ocr_chunk_index(job, store, routes, payload["doc_id"], saved)

        job.stage = JobStage.done
        job.progress = 1.0
        job.events.append(JobEvent(stage=JobStage.done, progress=1.0, message="готово"))
        store.save_job(job)
        if doc is not None:
            doc.status = DocStatus.indexed
            doc.page_count = n or doc.page_count
            store.save_document(doc)
    except Exception as exc:  # noqa: BLE001 — job records its own failure
        job.stage = JobStage.failed
        job.error = str(exc)
        job.events.append(JobEvent(stage=JobStage.failed, message=str(exc)))
        store.save_job(job)
        log.error("ingest_failed", job_id=job.job_id, doc_id=job.doc_id, error=str(exc))
        if doc is not None:
            doc.status = DocStatus.failed
            store.save_document(doc)


def _page_no(png_path: str) -> int:
    return int(Path(png_path).stem.split("_")[1])


def _ocr_chunk_index(job, store, routes: dict, doc_id: str, saved: list[str]) -> None:
    from PIL import Image  # type: ignore

    label = ", ".join(f"{r}:{e.name}" for r, e in routes.items())
    job.stage = JobStage.ocr
    job.events.append(JobEvent(stage=JobStage.ocr, progress=0.3,
                               message=f"OCR routes [{label}] · {len(saved)} стр."))
    store.save_job(job)

    pages = []
    for png in saved:
        with Image.open(png) as im:
            w, h = im.size
        engine_cache: dict[str, object] = {}   # run each unique engine ONCE per page
        results_by_route = {}
        for route, eng in routes.items():
            if eng.name not in engine_cache:
                engine_cache[eng.name] = eng.run(png)
            res = engine_cache[eng.name]
            if res.available and (res.text or res.blocks):
                results_by_route[route] = res
        if results_by_route:
            pages.append(parsed_page(doc_id, _page_no(png), results_by_route, w, h))
    parsed = build_parsed_document(doc_id, pages, route_map={r: e.name for r, e in routes.items()})

    job.stage = JobStage.chunk
    job.events.append(JobEvent(stage=JobStage.chunk, progress=0.7, message="chunking"))
    store.save_job(job)

    job.stage = JobStage.embed
    n_chunks = index_parsed_document(parsed, tenant_id="default")   # unique index_version (atomic re-ingest)
    job.events.append(JobEvent(stage=JobStage.embed, progress=0.95,
                               message=f"проиндексировано child-чанков: {n_chunks}"))
    log.info("ingest_indexed", job_id=job.job_id, doc_id=doc_id, chunks=n_chunks, routes=label)
    store.save_job(job)


def _stub_stages(job, store) -> None:
    for i, stage in enumerate([JobStage.ocr, JobStage.chunk, JobStage.embed, JobStage.graph]):
        job.stage = stage
        job.progress = min(0.99, 0.3 + 0.15 * i)
        job.events.append(JobEvent(stage=stage, progress=job.progress, message=f"[stub] {stage.value}"))
        store.save_job(job)
