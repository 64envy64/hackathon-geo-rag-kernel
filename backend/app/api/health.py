from __future__ import annotations

import socket
from urllib.parse import urlparse

from fastapi import APIRouter

from app.services.gateway import ProviderPolicy
from app.settings import get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "kernel"}


def _tcp_probe(url: str, scheme_default_port: int, timeout: float = 0.4) -> str:
    """Lightweight liveness probe: is the host:port actually reachable? (not just configured)."""
    if not url:
        return "off"
    raw = url
    if "://" not in raw:
        raw = "//" + raw
    parsed = urlparse(raw)
    host = parsed.hostname
    port = parsed.port or scheme_default_port
    if not host:
        return "misconfigured"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return "ok"
    except OSError:
        return "unreachable"


@router.get("/health/dependencies")
def health_dependencies() -> dict:
    s = get_settings()
    policy_ok = False
    endpoints = 0
    try:
        policy = ProviderPolicy.load(s.resolved_model_policy_path)
        policy_ok = len(policy.endpoints) > 0
        endpoints = len(policy.endpoints)
    except Exception:  # noqa: BLE001
        policy_ok = False

    # Real liveness probes (TCP reachability), not just "is a URL set".
    probes = {
        "postgres": _tcp_probe(s.postgres_dsn, 5432),
        "redis": _tcp_probe(s.redis_url, 6379),
        "qdrant": _tcp_probe(s.qdrant_url, 6333),
        "neo4j": _tcp_probe(s.neo4j_uri, 7687),
    }
    # LIGHTWEIGHT: configured modes + TCP probes ONLY. Does NOT init embedder/reranker, so a
    # /health poll never triggers a heavy BGE lazy-load. Resolved model ids live in /readiness/models.
    return {
        "status": "ok",
        "inference_mode": s.inference_mode.value,
        "no_network": s.no_network,
        "fast_ingestion_mode": s.fast_ingestion_mode,
        "egress_allowed": s.egress_allowed,
        "model_policy_loaded": policy_ok,
        "endpoints": endpoints,
        "embedder_mode": s.embedder_mode,
        "reranker_mode": s.reranker_mode,
        "rerank_candidate_cap": s.rerank_candidate_cap,
        "index_backend": s.index_backend,
        "dependencies": probes,   # ok | unreachable | off | misconfigured (real TCP probe)
    }


@router.get("/readiness/models")
def readiness_models() -> dict:
    """Heavy(ish) readiness: RESOLVES the embedder + reranker (may lazy-load BGE / fall back to
    stub in auto mode). Kept separate from /health so a liveness poll never pays that cost."""
    return {
        "status": "ok",
        "embedding_model_id": _embedding_model_id(),   # honest: BGE-M3 or stub actually active
        "reranker_model_id": _reranker_model_id(),     # honest: BGE reranker or stub actually active
    }


def _embedding_model_id() -> str:
    try:
        from app.services.indexing.embedder import get_embedder
        return get_embedder().model_id
    except Exception:  # noqa: BLE001
        return "unknown"


def _reranker_model_id() -> str:
    try:
        from app.services.rerank import get_reranker
        return get_reranker().model_id
    except Exception:  # noqa: BLE001
        return "unknown"
