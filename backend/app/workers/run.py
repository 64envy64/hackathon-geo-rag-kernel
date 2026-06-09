"""Worker entrypoint. The skeleton uses an in-process InMemoryJobQueue (ingestion runs
inline in the API), so this is an idle placeholder until Dramatiq actors are wired with
the `stores` extra + Redis. Keeps the compose `worker` service from crash-looping."""
from __future__ import annotations

import time

from app.logging_config import configure_logging, get_logger
from app.settings import get_settings


def main() -> None:
    s = get_settings()
    configure_logging(s.log_level)
    log = get_logger("worker")
    log.info("worker_idle", note="InMemoryJobQueue active; Dramatiq actors not yet wired",
             inference_mode=s.inference_mode.value)
    while True:  # pragma: no cover
        time.sleep(60)


if __name__ == "__main__":
    main()
