"""Dramatiq actors. Broker module for the worker process:

    cd kernel && uv run --extra stores --extra ingest --extra embed python -m app.workers.run

(run.py boots `dramatiq app.workers.tasks --processes 1 --threads 1` with PYTHONPATH=backend.)

Broker selection is guarded by REDIS_URL: a real RedisBroker when set, otherwise a StubBroker
WITH a logged warning (offline tests register actors without a server). Payloads are plain
JSON dicts — the actor reopens settings/store itself; no live objects cross the broker."""
from __future__ import annotations

import dramatiq

from app.logging_config import get_logger
from app.settings import get_settings

log = get_logger("worker.tasks")

INGEST_TIME_LIMIT_MS = 30 * 60 * 1000  # 30 min — full-document OCR on CPU is slow


def _make_broker() -> dramatiq.Broker:
    s = get_settings()
    if s.redis_url:
        from dramatiq.brokers.redis import RedisBroker
        log.info("dramatiq_broker", broker="redis", url=s.redis_url)
        return RedisBroker(url=s.redis_url)
    from dramatiq.brokers.stub import StubBroker
    log.warning("dramatiq_broker_stub",
                reason="REDIS_URL empty — actors registered on StubBroker (offline/tests only); "
                       "set REDIS_URL for a real queue")
    return StubBroker()


dramatiq.set_broker(_make_broker())


@dramatiq.actor(max_retries=1, time_limit=INGEST_TIME_LIMIT_MS)
def ingest_document(payload: dict) -> None:
    """Run the ingestion pipeline for one uploaded document.

    Payload contract (see app.services.ingest.pipeline.run_ingestion and the producer in
    app.api.documents.upload_document):
        {"job_id": str, "doc_id": str, "pdf_path": str, "out_dir": str, "fast": bool,
         "format": str (optional — re-detected from file magic when absent)}

    The pipeline reopens get_store()/get_settings() inside the worker process — with
    STORE_BACKEND=postgres the job/document state it writes is visible to the API process.
    """
    from app.services.ingest import pipeline  # late import: heavy deps load in the worker only

    log.info("ingest_document_start", job_id=payload.get("job_id"), doc_id=payload.get("doc_id"))
    pipeline.run_ingestion(payload)
    log.info("ingest_document_done", job_id=payload.get("job_id"), doc_id=payload.get("doc_id"))
