"""Job-queue tests: backend selection (offline, fail-closed strict mode) and the Dramatiq
ingest actor wired through a StubBroker — NO Redis server needed."""
from __future__ import annotations

import importlib

import pytest

dramatiq = pytest.importorskip("dramatiq")


@pytest.fixture()
def queue_env(monkeypatch):
    from app.settings import reset_settings
    from app.workers.job_queue import reset_job_queue

    def _reset():
        reset_settings()
        reset_job_queue()

    _reset()
    yield monkeypatch
    _reset()


# ── selection ────────────────────────────────────────────────────────────────

def test_explicit_memory_queue(queue_env):
    queue_env.setenv("QUEUE_BACKEND", "memory")
    from app.workers.job_queue import InMemoryJobQueue, get_job_queue
    assert isinstance(get_job_queue(), InMemoryJobQueue)


def test_auto_without_redis_url_selects_memory(queue_env):
    queue_env.setenv("QUEUE_BACKEND", "auto")
    queue_env.setenv("REDIS_URL", "")
    from app.workers.job_queue import InMemoryJobQueue, get_job_queue
    assert isinstance(get_job_queue(), InMemoryJobQueue)


def test_auto_with_unreachable_redis_falls_back_to_memory(queue_env):
    queue_env.setenv("QUEUE_BACKEND", "auto")
    queue_env.setenv("REDIS_URL", "redis://localhost:59999/0")  # closed port -> instant refusal
    from app.workers import job_queue
    job_queue._ping_cache.clear()
    assert isinstance(job_queue.get_job_queue(), job_queue.InMemoryJobQueue)


def test_strict_dramatiq_without_redis_url_fails_closed(queue_env):
    queue_env.setenv("QUEUE_BACKEND", "dramatiq")
    queue_env.setenv("REDIS_URL", "")
    from app.workers.job_queue import get_job_queue
    with pytest.raises(RuntimeError, match="REDIS_URL"):
        get_job_queue()


def test_strict_dramatiq_with_unreachable_redis_fails_closed(queue_env):
    queue_env.setenv("QUEUE_BACKEND", "dramatiq")
    queue_env.setenv("REDIS_URL", "redis://localhost:59999/0")
    from app.workers import job_queue
    job_queue._ping_cache.clear()
    with pytest.raises(RuntimeError, match="unreachable"):
        job_queue.get_job_queue()


def test_unknown_queue_backend_rejected(queue_env):
    queue_env.setenv("QUEUE_BACKEND", "celery")
    from app.workers.job_queue import get_job_queue
    with pytest.raises(RuntimeError, match="QUEUE_BACKEND"):
        get_job_queue()


# ── dramatiq actor on a StubBroker ───────────────────────────────────────────

def test_ingest_actor_processes_payload_on_stub_broker(queue_env):
    """REDIS_URL empty -> tasks module registers on a StubBroker (with a logged warning);
    the actor must round-trip a broker-serialized payload into pipeline.run_ingestion."""
    queue_env.setenv("REDIS_URL", "")
    from app.settings import reset_settings
    reset_settings()

    import app.workers.tasks as tasks
    tasks = importlib.reload(tasks)  # rebuild the broker from the patched settings
    from dramatiq.brokers.stub import StubBroker
    broker = dramatiq.get_broker()
    assert isinstance(broker, StubBroker)
    broker.emit_after("process_boot")

    calls: list[dict] = []
    from app.services.ingest import pipeline
    queue_env.setattr(pipeline, "run_ingestion", lambda payload: calls.append(payload))

    payload = {"job_id": "job_stub", "doc_id": "doc_stub", "pdf_path": "/tmp/x.pdf",
               "out_dir": "/tmp/out", "fast": False}
    tasks.ingest_document.send(payload)

    worker = dramatiq.Worker(broker, worker_timeout=100)
    worker.start()
    try:
        broker.join(tasks.ingest_document.queue_name, fail_fast=True)
        worker.join()
    finally:
        worker.stop()

    assert calls == [payload]


def test_ingest_actor_options_match_contract(queue_env):
    queue_env.setenv("REDIS_URL", "")
    from app.settings import reset_settings
    reset_settings()
    import app.workers.tasks as tasks
    tasks = importlib.reload(tasks)
    assert tasks.ingest_document.options["max_retries"] == 1
    assert tasks.ingest_document.options["time_limit"] == 30 * 60 * 1000
