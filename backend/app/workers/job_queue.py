"""JobQueue interface so Dramatiq/RQ/Celery are swappable by config and the ingestion
pipeline is never rewritten.

CONTRACT: enqueue(task, payload) where `task` is a module-level callable taking ONE
JSON-serializable dict `payload`. No live objects (store/session) cross the boundary —
the task reopens them itself. This is exactly what a broker requires.

Backends (QUEUE_BACKEND, see get_job_queue):
  memory   — daemon thread per enqueue (non-blocking upload, offline skeleton).
  dramatiq — sends the `ingest_document` actor to Redis; a separate worker process
             (python -m app.workers.run) consumes it. Strict mode fails closed.
  auto     — dramatiq when REDIS_URL is set AND a 1s ping succeeds, else memory with a
             LOUD warning (never silently).
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from app.logging_config import get_logger

log = get_logger("worker.queue")

Task = Callable[[dict], None]

_PING_TTL_S = 30.0
_ping_cache: dict[str, tuple[float, bool]] = {}


def probe_redis(url: str, timeout: float = 1.0) -> bool:
    """True when Redis answers PING within `timeout`. Cached briefly; never raises."""
    now = time.monotonic()
    hit = _ping_cache.get(url)
    if hit and now - hit[0] < _PING_TTL_S:
        return hit[1]
    ok = False
    try:
        import redis  # lazy: 'stores' extra
        client = redis.Redis.from_url(url, socket_connect_timeout=timeout, socket_timeout=timeout)
        try:
            ok = bool(client.ping())
        finally:
            client.close()
    except ImportError:
        log.warning("redis_probe_no_driver",
                    hint="redis missing — install the 'stores' extra (uv sync --extra stores)")
    except Exception as exc:  # noqa: BLE001 — probe must never raise
        log.warning("redis_probe_failed", url=url, error=str(exc))
    _ping_cache[url] = (now, ok)
    return ok


class InMemoryJobQueue:
    name = "in-memory"

    def enqueue(self, task: Task, payload: dict) -> str:
        threading.Thread(target=task, args=(payload,), daemon=True).start()
        return "inline-thread"


class DramatiqJobQueue:
    """Sends the ingest actor to Redis. Strict by construction: raises with an actionable
    message when Redis/dramatiq are unavailable (auto-fallback happens in get_job_queue)."""

    name = "dramatiq"

    def __init__(self, redis_url: str):
        if not redis_url:
            raise RuntimeError(
                "QUEUE_BACKEND=dramatiq but REDIS_URL is empty — set it in .env "
                "(e.g. redis://localhost:6379/0) or use QUEUE_BACKEND=memory.")
        if not probe_redis(redis_url, timeout=1.0):
            raise RuntimeError(
                f"QUEUE_BACKEND=dramatiq but Redis at {redis_url} is unreachable — start it "
                "(docker compose --profile remote up -d redis) or set QUEUE_BACKEND=memory.")
        self.redis_url = redis_url
        # Importing tasks registers the RedisBroker + actors (guarded by REDIS_URL inside).
        from app.workers import tasks
        self._tasks = tasks

    def enqueue(self, task: Task, payload: dict) -> str:
        # `task` stays in the signature for interface parity; ingestion is the only actor.
        msg = self._tasks.ingest_document.send(payload)
        log.info("job_enqueued", queue=self.name, message_id=msg.message_id,
                 job_id=payload.get("job_id"), doc_id=payload.get("doc_id"))
        return msg.message_id


_queue = None


def get_job_queue():
    global _queue
    if _queue is None:
        from app.settings import get_settings
        s = get_settings()
        mode = (s.queue_backend or "auto").strip().lower()
        if mode == "memory":
            _queue = InMemoryJobQueue()
        elif mode == "dramatiq":
            _queue = DramatiqJobQueue(s.redis_url)  # fail-closed
        elif mode == "auto":
            if s.redis_url and probe_redis(s.redis_url, timeout=1.0):
                _queue = DramatiqJobQueue(s.redis_url)
            else:
                if s.redis_url:
                    log.warning("queue_backend_fallback", selected="memory", requested="auto",
                                url=s.redis_url,
                                reason="REDIS_URL set but Redis unreachable (1s ping) — jobs "
                                       "run inline in the API process")
                _queue = InMemoryJobQueue()
        else:
            raise RuntimeError(f"Unknown QUEUE_BACKEND={mode!r} — expected auto | memory | dramatiq.")
        log.info("job_queue_selected", queue=_queue.name)
    return _queue


def reset_job_queue() -> None:
    global _queue
    _queue = None
