"""Worker entrypoint (compose `worker` service + local dev).

When REDIS_URL is set, dramatiq is installed and Redis answers a ping, this boots a REAL
Dramatiq worker consuming app.workers.tasks (ingest_document):

    dramatiq app.workers.tasks --processes 1 --threads 1     # PYTHONPATH=backend

Local launch (M1 dev box):

    cd kernel && uv run --extra stores --extra ingest --extra embed python -m app.workers.run

Otherwise it logs a LOUD warning and idles (never a silent downgrade, and the compose
service never crash-loops while Redis is still starting)."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from app.logging_config import configure_logging, get_logger
from app.settings import get_settings

# kernel/backend — the import root for `app.*` inside the dramatiq subprocess.
BACKEND_DIR = Path(__file__).resolve().parents[2]


def _dramatiq_ready(s, log) -> bool:
    if not s.redis_url:
        log.warning("worker_no_redis_url", hint="set REDIS_URL to enable the Dramatiq worker")
        return False
    try:
        import dramatiq  # noqa: F401 — presence check only ('stores' extra)
    except ImportError:
        log.warning("worker_no_dramatiq",
                    hint="install the 'stores' extra: uv sync --extra stores")
        return False
    from app.workers.job_queue import probe_redis
    if not probe_redis(s.redis_url, timeout=2.0):
        log.warning("worker_redis_unreachable", url=s.redis_url,
                    hint="docker compose --profile remote up -d redis")
        return False
    return True


def main() -> None:
    s = get_settings()
    configure_logging(s.log_level)
    log = get_logger("worker")

    if _dramatiq_ready(s, log):
        env = os.environ.copy()
        env["PYTHONPATH"] = (str(BACKEND_DIR) + os.pathsep + env["PYTHONPATH"]
                             if env.get("PYTHONPATH") else str(BACKEND_DIR))
        cmd = [sys.executable, "-m", "dramatiq", "app.workers.tasks",
               "--processes", "1", "--threads", "1"]
        log.info("worker_start_dramatiq", cmd=" ".join(cmd), redis_url=s.redis_url,
                 inference_mode=s.inference_mode.value)
        raise SystemExit(subprocess.call(cmd, env=env, cwd=str(BACKEND_DIR)))

    log.warning("worker_idle",
                note="Dramatiq disabled — InMemoryJobQueue runs jobs inline in the API process",
                inference_mode=s.inference_mode.value)
    while True:  # pragma: no cover
        time.sleep(60)


if __name__ == "__main__":
    main()
