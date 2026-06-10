"""Kernel API entrypoint. Runs out-of-the-box offline (NO_NETWORK=true, StubProvider).

  cd backend && uvicorn app.main:app --reload
  curl localhost:8000/health
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import audit, documents, graph, health, jobs, query
from app.logging_config import configure_logging, get_logger
from app.settings import REPO_ROOT, get_settings

s = get_settings()
configure_logging(s.log_level)
log = get_logger("app")


@asynccontextmanager
async def lifespan(_: FastAPI):
    log.info("startup", inference_mode=s.inference_mode.value, no_network=s.no_network,
             fast_ingestion_mode=s.fast_ingestion_mode,
             store_backend=s.store_backend, queue_backend=s.queue_backend,
             index_backend=s.index_backend, graph_backend=s.graph_backend)
    yield
    # shutdown — close infra drivers/clients (no-ops for in-memory backends, fail-soft).
    from app.services.graph.store import close_graph_store
    from app.services.indexing.index import close_index
    from app.store import close_store
    for target, closer in (("index", close_index), ("graph", close_graph_store),
                           ("store", close_store)):
        try:
            closer()
        except Exception as exc:  # noqa: BLE001 — shutdown must never crash the app
            log.warning("shutdown_close_failed", target=target, error=str(exc))
    try:
        from app.stores.pg import dispose_engines
        dispose_engines()   # shared SQLAlchemy pools (facts store / audit sink)
    except ImportError:
        pass  # 'stores' extra not installed — nothing pooled
    log.info("shutdown_complete")


app = FastAPI(
    title="Kernel — Geo Document AI (RAG/GraphRAG)",
    version="0.1.0",
    description="Open-weight, on-prem Document-AI for subsurface geology. "
                "Every answer cited to a local page region. No citation = no answer.",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(documents.router)
app.include_router(jobs.router)
app.include_router(query.router)
app.include_router(graph.router)
app.include_router(audit.router)


@app.get("/")
def root() -> dict:
    return {"service": "kernel", "docs": "/docs", "health": "/health", "viewer": "/viewer"}


# ── bbox-viewer (hero feature) ──
_FRONTEND = REPO_ROOT / "frontend"


@app.get("/viewer", include_in_schema=False)
def viewer():
    """Zero-build vanilla bbox-viewer (no npm needed) — demoable hero surface."""
    f = _FRONTEND / "viewer.html"
    if not f.exists():
        raise HTTPException(status_code=404, detail="viewer.html not found")
    return FileResponse(str(f), media_type="text/html")


# static assets for the vanilla viewer (viewer.js etc.)
if _FRONTEND.exists():
    app.mount("/ui", StaticFiles(directory=str(_FRONTEND)), name="ui")
# built React app (npm run build in frontend/react) — served if present
_REACT_DIST = _FRONTEND / "react" / "dist"
@app.get("/app", include_in_schema=False)
def react_app_index():
    f = _REACT_DIST / "index.html"
    if not f.exists():
        raise HTTPException(status_code=404, detail="React app is not built")
    return FileResponse(str(f), media_type="text/html")


if _REACT_DIST.exists():
    app.mount("/app", StaticFiles(directory=str(_REACT_DIST), html=True), name="app")
