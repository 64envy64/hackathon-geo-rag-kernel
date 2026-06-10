"""Ingestion pipeline orchestration. Takes a SERIALIZABLE dict payload (broker-ready) and
reopens the store itself. FORMAT-aware (pdf/image/djvu/docx via sources.py) and
engine-AGNOSTIC downstream:

    detect format -> render (per-format source) -> OCR(any available engine)
                  -> ParsedDocument -> chunks -> hybrid index

DOCX is the geometry-less branch: Docling parses it straight into a ParsedDocument
(blocks with bbox=None, no page PNGs) and goes to chunk/index directly — no OCR.
When no OCR engine is installed, render still runs and the downstream stages are skipped with
a clear warning (the system stays honest, never fabricates chunks). FAST_INGESTION_MODE /
RENDER_MAX_PAGES cap how many pages are OCR'd inline.
"""
from __future__ import annotations

import re
from pathlib import Path

from app.logging_config import get_logger
from app.schemas.documents import DocStatus
from app.schemas.jobs import JobEvent, JobStage
from app.services.indexing.build import index_parsed_document
from app.services.parsing.parsed_adapter import build_parsed_document, parsed_page
from app.settings import get_settings
from app.store import get_store

from .sources import detect_format, get_source

log = get_logger("ingest")

_FIGURE_HINT_RE = re.compile(
    r"\bрис(?:\.|унок|унка|унке)?\b|карт\w*|разрез\w*|схем\w*|профил\w*|колонк\w*",
    re.IGNORECASE,
)
_TABLE_HINT_RE = re.compile(
    r"\bтабл(?:\.|ица|ицы|ице|ицу|ичных)?\b|порист\w*|проницаем\w*|нефтенасыщ\w*|"
    r"газонасыщ\w*|содержан\w*|мд\b|%\s*$|[=∑∫√≈≤≥]|\\frac|горизонт\s+\d",
    re.IGNORECASE | re.MULTILINE,
)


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


def _detect_payload_format(payload: dict, src_path: str) -> str:
    """Format comes through the broker payload when the API detected it; otherwise re-detect
    from the file itself (CLI / legacy payloads). Defaults to pdf for backward compatibility."""
    fmt = payload.get("format")
    if fmt:
        return fmt
    head = b""
    try:
        with open(src_path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        pass
    return detect_format(Path(src_path).name, payload.get("mime_type"), head) or "pdf"


def run_ingestion(payload: dict) -> None:
    store = get_store()
    s = get_settings()
    job = store.get_job(payload["job_id"])
    if job is None:
        log.error("ingest_no_job", job_id=payload.get("job_id"))
        return
    doc = store.get_document(payload["doc_id"])
    src_path = payload["pdf_path"]      # key kept broker-stable; holds ANY supported format
    out_dir = payload["out_dir"]
    job.fast_ingestion = bool(payload.get("fast", s.fast_ingestion_mode))

    try:
        fmt = _detect_payload_format(payload, src_path)
        source = get_source(fmt)

        indexed_units = 0
        if fmt == "docx":
            # ── DOCX: Docling parse, no pixel geometry, no page PNGs ──
            n, indexed_units = _docx_parse_index(job, store, source, payload["doc_id"], src_path)
        else:
            # ── RENDER (real; djvu converts to PDF once inside the source handler) ──
            n = source.page_count(src_path)
            job.stage = JobStage.render
            store.save_job(job)
            limit = s.render_max_pages
            page_idxs = list(range(n if not limit else min(n, limit)))
            saved = source.render_pages(src_path, out_dir, page_idxs)
            job.rendered_dir = out_dir
            job.rendered_pages = len(saved)
            job.events.append(JobEvent(stage=JobStage.render, page=len(saved), pages_total=n,
                                       progress=0.15,
                                       message=f"rendered {len(saved)}/{n} стр. -> {out_dir}"))
            store.save_job(job)

            routes = _resolve_routes()
            if not routes or not saved:
                if routes:
                    job.warnings.append("render produced no pages — downstream skipped")
                    _stub_stages(job, store)
                else:
                    job.warnings.append(
                        "no OCR route operational (run bash scripts/bakeoff.sh or bakeoff_docker.sh; "
                        "check TESSERACT_CMD on Windows) — trying embedded PDF text layer fallback")
                    indexed_units = _text_layer_parse_index(
                        job, store, source, payload["doc_id"], src_path, page_idxs)
            else:
                indexed_units = _ocr_chunk_index(job, store, routes, payload["doc_id"], saved)

        # status is INDEXED only when something actually landed in the index — a doc that merely
        # rendered (no OCR engine / 0 chunks) must NOT short-circuit dedup as "indexed" forever.
        if indexed_units > 0:
            job.stage = JobStage.done
            job.progress = 1.0
            job.events.append(JobEvent(stage=JobStage.done, progress=1.0, message="готово"))
            store.save_job(job)
            if doc is not None:
                doc.status = DocStatus.indexed
                doc.page_count = n or doc.page_count
                store.save_document(doc)
        else:
            job.stage = JobStage.failed
            job.error = "rendered, but nothing was indexed (no OCR engine or 0 chunks) — re-ingest allowed"
            job.events.append(JobEvent(stage=JobStage.failed, message=job.error))
            store.save_job(job)
            log.error("ingest_nothing_indexed", job_id=job.job_id, doc_id=job.doc_id)
            if doc is not None:
                doc.status = DocStatus.failed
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


def _ocr_chunk_index(job, store, routes: dict, doc_id: str, saved: list[str]) -> int:
    from PIL import Image  # type: ignore

    label = ", ".join(f"{r}:{e.name}" for r, e in routes.items())
    job.stage = JobStage.ocr
    job.events.append(JobEvent(stage=JobStage.ocr, progress=0.3,
                               message=f"OCR routes [{label}] · {len(saved)} стр."))
    store.save_job(job)

    pages = []
    skipped_pages = 0
    for png in saved:
        with Image.open(png) as im:
            w, h = im.size
        engine_cache: dict[str, object] = {}   # run each unique engine ONCE per page
        results_by_route = {}
        for route, eng in routes.items():
            if route == "figure_vlm" and not _should_run_figure_vlm(results_by_route):
                continue
            if route == "table_formula" and not _should_run_table_formula(results_by_route):
                continue
            if eng.name not in engine_cache:
                engine_cache[eng.name] = eng.run(png)
            res = engine_cache[eng.name]
            if res.available and (res.text or res.blocks):
                results_by_route[route] = res
        if results_by_route:
            pages.append(parsed_page(doc_id, _page_no(png), results_by_route, w, h))
        else:
            skipped_pages += 1   # every engine failed/empty on this page — say so, don't hide holes
    if skipped_pages:
        job.warnings.append(f"OCR пропустил {skipped_pages} стр. (все движки вернули пусто)")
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
    return n_chunks


def _text_layer_parse_index(job, store, source, doc_id: str, src_path: str,
                            page_idxs: list[int]) -> int:
    """Fallback for born-digital PDFs when OCR engines are unavailable.

    This keeps text-PDF extraction separate from the scanned-document OCR path. If the text
    layer is empty, the existing "nothing indexed" failure remains honest.
    """
    parse = getattr(source, "parse_text_layer", None)
    if parse is None:
        job.warnings.append("no OCR engine and this format has no text-layer fallback")
        _stub_stages(job, store)
        return 0

    job.stage = JobStage.layout
    job.events.append(JobEvent(stage=JobStage.layout, progress=0.35,
                               message="PDF text layer fallback: PyMuPDF blocks"))
    store.save_job(job)

    parsed = parse(src_path, doc_id, page_idxs)
    text_blocks = sum(1 for p in parsed.pages for b in p.blocks if (b.text or "").strip())
    if text_blocks == 0:
        job.warnings.append("embedded text layer is empty — OCR is required for this document")
        _stub_stages(job, store)
        return 0

    job.stage = JobStage.chunk
    job.events.append(JobEvent(stage=JobStage.chunk, progress=0.7, message="chunking"))
    store.save_job(job)

    job.stage = JobStage.embed
    n_chunks = index_parsed_document(parsed, tenant_id="default")
    job.events.append(JobEvent(stage=JobStage.embed, progress=0.95,
                               message=f"indexed child chunks from text layer: {n_chunks}"))
    log.info("ingest_indexed_text_layer", job_id=job.job_id, doc_id=doc_id, chunks=n_chunks,
             text_blocks=text_blocks)
    store.save_job(job)
    return n_chunks


def _should_run_figure_vlm(results_by_route: dict) -> bool:
    """Avoid sending every page through a slow VLM. Run figure_vlm when the text route
    has no result yet (figure-only config) or when OCR text/captions suggest a figure page."""
    text_res = results_by_route.get("text_ocr")
    if text_res is None:
        return True
    blob = "\n".join([getattr(text_res, "text", "") or "",
                      *[getattr(b, "text", "") or "" for b in getattr(text_res, "blocks", [])]])
    return bool(_FIGURE_HINT_RE.search(blob))


def _should_run_table_formula(results_by_route: dict) -> bool:
    """Run the heavier table/formula route only when text OCR hints at tabular/numeric
    structure. If the deployment enables only table_formula, run it because there is no
    cheaper text signal to filter on."""
    text_res = results_by_route.get("text_ocr")
    if text_res is None:
        return True
    blob = "\n".join([getattr(text_res, "text", "") or "",
                      *[getattr(b, "text", "") or "" for b in getattr(text_res, "blocks", [])]])
    return bool(_TABLE_HINT_RE.search(blob))


def _docx_parse_index(job, store, source, doc_id: str, src_path: str) -> tuple[int, int]:
    """DOCX branch: Docling -> ParsedDocument (bbox=None blocks) -> chunk -> index.
    Returns (pages, indexed_chunks). No render/OCR; page-image endpoint honestly 404s."""
    job.stage = JobStage.render
    job.rendered_pages = 0
    job.warnings.append("no page preview for docx")
    job.events.append(JobEvent(stage=JobStage.render, progress=0.1,
                               message="DOCX: предпросмотр страниц недоступен (нет пиксельной геометрии)"))
    store.save_job(job)

    job.stage = JobStage.layout
    job.events.append(JobEvent(stage=JobStage.layout, progress=0.3, message="Docling: парсинг DOCX"))
    store.save_job(job)
    parsed = source.parse(src_path, doc_id)     # raises honestly if docling is missing

    job.stage = JobStage.chunk
    job.events.append(JobEvent(stage=JobStage.chunk, progress=0.7, message="chunking"))
    store.save_job(job)

    job.stage = JobStage.embed
    n_chunks = index_parsed_document(parsed, tenant_id="default")
    job.events.append(JobEvent(stage=JobStage.embed, progress=0.95,
                               message=f"проиндексировано child-чанков: {n_chunks}"))
    log.info("ingest_indexed_docx", job_id=job.job_id, doc_id=doc_id, chunks=n_chunks,
             pages=len(parsed.pages))
    store.save_job(job)
    return len(parsed.pages), n_chunks


def _stub_stages(job, store) -> None:
    for i, stage in enumerate([JobStage.ocr, JobStage.chunk, JobStage.embed, JobStage.graph]):
        job.stage = stage
        job.progress = min(0.99, 0.3 + 0.15 * i)
        job.events.append(JobEvent(stage=stage, progress=job.progress, message=f"[stub] {stage.value}"))
        store.save_job(job)
