"""/readiness/models contract (offline, stubs active) + the env-precedence assumption that
keeps the test suite isolated from the real-stack .env at the repo root."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_readiness_models_reports_llm_routes_and_stub_flags():
    body = client.get("/readiness/models").json()
    assert body["status"] == "ok"
    # offline test profile (pinned by conftest): everything is honestly flagged as stubbed
    assert body["inference_mode"] == "remote"
    assert body["no_network"] is True
    assert body["embedding_model_id"] == "stub-hash-64"
    assert body["reranker_model_id"] == "stub-reranker-lexical"
    assert body["embedder_is_stub"] is True
    assert body["reranker_is_stub"] is True
    assert body["llm_is_stub"] is True
    # LLM/VLM routes resolved via gateway PREFLIGHT (select only, provider never called)
    for key in ("answer_model", "extract_model", "vlm_model"):
        route = body[key]
        assert route["model_id"], f"{key} did not resolve"
        assert route["provider"]
        assert route["egress"] == "remote"   # INFERENCE_MODE=remote in the test profile
        assert route["stub"] is True         # NO_NETWORK=true -> every call would be stubbed


def test_readiness_models_local_mode_resolves_ollama_routes(monkeypatch):
    # local mode + network allowed -> preflight resolves the ollama endpoints, no stub flags.
    # select() is preflight-only: no HTTP call happens, so this is safe offline.
    monkeypatch.setenv("INFERENCE_MODE", "local")
    monkeypatch.setenv("NO_NETWORK", "false")
    from app.services.gateway import reset_gateway
    from app.settings import reset_settings
    reset_settings()
    reset_gateway()

    body = client.get("/readiness/models").json()
    assert body["inference_mode"] == "local"
    assert body["no_network"] is False
    assert body["answer_model"]["model_id"] == "qwen3:4b"
    assert body["answer_model"]["provider"] == "ollama"
    assert body["answer_model"]["egress"] == "local"
    assert body["answer_model"]["stub"] is False
    assert body["extract_model"]["model_id"] == "qwen3:4b"
    assert body["vlm_model"]["model_id"] == "gemma3:4b"
    assert body["vlm_model"]["provider"] == "ollama"
    assert body["llm_is_stub"] is False
    # embedder/reranker stay stubs in this test env (auto mode, no weights) — honest flags
    assert body["embedder_is_stub"] is True


def test_env_vars_override_env_file(monkeypatch):
    """The whole test-isolation strategy rests on this: pydantic-settings gives os.environ
    priority over the env_file (.env). If this ever breaks, the repo .env (real local stack)
    would poison the offline suite."""
    from app.settings import Settings

    monkeypatch.setenv("NO_NETWORK", "false")
    monkeypatch.setenv("INDEX_BACKEND", "qdrant")
    assert Settings().no_network is False
    assert Settings().index_backend == "qdrant"

    monkeypatch.setenv("NO_NETWORK", "true")
    monkeypatch.setenv("INDEX_BACKEND", "memory")
    assert Settings().no_network is True
    assert Settings().index_backend == "memory"


def test_session_env_pin_is_in_effect():
    # conftest pinned the offline profile for the session; the real .env must not leak through
    from app.settings import get_settings
    s = get_settings()
    assert s.no_network is True
    assert s.inference_mode.value == "remote"
    assert s.index_backend == "memory"
    assert s.graph_backend == "memory"
    assert s.embedder_mode == "auto"
    assert s.reranker_mode == "auto"
    assert s.postgres_dsn == "" and s.redis_url == "" and s.qdrant_url == "" and s.neo4j_uri == ""
