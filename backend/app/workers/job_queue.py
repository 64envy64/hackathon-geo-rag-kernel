"""JobQueue interface so Dramatiq/RQ/Celery are swappable by config and the ingestion
pipeline is never rewritten.

CONTRACT: enqueue(task, payload) where `task` is a module-level callable taking ONE
JSON-serializable dict `payload`. No live objects (store/session) cross the boundary —
the task reopens them itself. This is exactly what a broker requires.

InMemoryJobQueue runs the task in a daemon thread (non-blocking upload, realistic
async semantics) for the offline skeleton.
"""
from __future__ import annotations

import threading
from typing import Callable

Task = Callable[[dict], None]


class InMemoryJobQueue:
    name = "in-memory"

    def enqueue(self, task: Task, payload: dict) -> str:
        threading.Thread(target=task, args=(payload,), daemon=True).start()
        return "inline-thread"


class DramatiqJobQueue:  # pragma: no cover - wired when `stores` extra + Redis present
    name = "dramatiq"

    def __init__(self, redis_url: str):
        self.redis_url = redis_url

    def enqueue(self, task: Task, payload: dict) -> str:
        # Register `task` as a dramatiq actor in tasks.py and .send(payload) here.
        raise NotImplementedError("Wire dramatiq actors in app/workers/tasks.py once Redis is available.")


_queue = None


def get_job_queue():
    global _queue
    if _queue is None:
        _queue = InMemoryJobQueue()
    return _queue
