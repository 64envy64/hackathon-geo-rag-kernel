"""Persistent store backends (Postgres) + backend selection helpers.

This package is import-light on purpose: nothing here pulls sqlalchemy/psycopg at module
import time, so the base (no-extras) install keeps working. The heavy implementations live
in `app.stores.pg` and are imported lazily ONLY when postgres is actually selected.

Selection contract (shared by document store / facts store / audit sink):
  STORE_BACKEND=memory    -> in-memory, always.
  STORE_BACKEND=postgres  -> strict, fail-closed: misconfiguration/unreachable server raises
                             with an actionable message (never silently downgrades).
  STORE_BACKEND=auto      -> postgres when POSTGRES_DSN is set AND a short connection probe
                             succeeds; otherwise in-memory with a LOUD structlog warning.
"""
from __future__ import annotations

import time

from app.logging_config import get_logger

log = get_logger("stores")

# Probe results are cached per-DSN so test suites / repeated singleton resets do not pay
# the connection timeout over and over while infra is down.
_PROBE_TTL_S = 30.0
_probe_cache: dict[str, tuple[float, bool]] = {}


def reset_probe_cache() -> None:
    _probe_cache.clear()


def probe_postgres(dsn: str, timeout: float = 2.0) -> bool:
    """True when `SELECT 1` works within `timeout` seconds. Never raises."""
    now = time.monotonic()
    hit = _probe_cache.get(dsn)
    if hit and now - hit[0] < _PROBE_TTL_S:
        return hit[1]
    ok = False
    try:
        import sqlalchemy as sa
        engine = sa.create_engine(dsn, connect_args={"connect_timeout": max(1, int(timeout))})
        try:
            with engine.connect() as conn:
                conn.execute(sa.text("SELECT 1"))
            ok = True
        finally:
            engine.dispose()
    except ImportError:
        log.warning("postgres_probe_no_driver",
                    hint="sqlalchemy/psycopg missing — install the 'stores' extra (uv sync --extra stores)")
    except Exception as exc:  # noqa: BLE001 — probe must never raise
        log.warning("postgres_probe_failed", dsn_host=_safe_host(dsn), error=str(exc))
    _probe_cache[dsn] = (now, ok)
    return ok


def _safe_host(dsn: str) -> str:
    """Host:port part of a DSN for logs — never leak credentials."""
    tail = dsn.rsplit("@", 1)[-1]
    return tail.split("/", 1)[0] if tail else "?"


def select_store_backend(settings) -> str:
    """Resolve STORE_BACKEND to a concrete backend name: 'postgres' | 'memory'.

    Strict 'postgres' fails closed on missing DSN here; connection failures fail closed
    inside the Postgres constructors (clear actionable error). 'auto' falls back to memory
    WITH a logged warning — never silently.
    """
    mode = (getattr(settings, "store_backend", "auto") or "auto").strip().lower()
    if mode == "memory":
        return "memory"
    if mode == "postgres":
        if not settings.postgres_dsn:
            raise RuntimeError(
                "STORE_BACKEND=postgres but POSTGRES_DSN is empty — set it in .env, e.g. "
                "postgresql+psycopg://kernel:kernel@localhost:5432/kernel "
                "(or use STORE_BACKEND=memory for the offline skeleton).")
        return "postgres"
    if mode != "auto":
        raise RuntimeError(f"Unknown STORE_BACKEND={mode!r} — expected auto | memory | postgres.")
    # auto
    if not settings.postgres_dsn:
        return "memory"
    if probe_postgres(settings.postgres_dsn, timeout=2.0):
        return "postgres"
    log.warning("store_backend_fallback", selected="memory", requested="auto",
                dsn_host=_safe_host(settings.postgres_dsn),
                reason="POSTGRES_DSN set but Postgres unreachable (2s probe) — "
                       "falling back to in-memory store; data will NOT persist")
    return "memory"
