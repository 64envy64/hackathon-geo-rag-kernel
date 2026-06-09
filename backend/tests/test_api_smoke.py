"""End-to-end smoke over the API with the offline stub. Verifies the deterministic
abstention path and the citation-locality contract."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_health_dependencies_reports_policy():
    r = client.get("/health/dependencies")
    body = r.json()
    assert body["model_policy_loaded"] is True
    assert body["endpoints"] > 0
    assert body["no_network"] is True
    # /health stays LIGHTWEIGHT: it reports modes but does NOT resolve (lazy-load) the models
    assert body["embedder_mode"] == "auto"
    assert body["reranker_mode"] == "auto"
    assert "embedding_model_id" not in body
    assert "reranker_model_id" not in body


def test_readiness_models_resolves_ids():
    # the heavy check lives here (may lazy-load BGE / fall back to stub), separate from /health
    body = client.get("/readiness/models").json()
    assert body["embedding_model_id"] == "stub-hash-64"
    assert body["reranker_model_id"] == "stub-reranker-lexical"


def test_query_abstains_without_evidence():
    r = client.post("/query", json={"question": "Какая нефтенасыщенность пласта БС10 в скважине №247?"})
    assert r.status_code == 200
    body = r.json()
    # No evidence in the empty skeleton index -> deterministic refusal, no hallucination.
    assert body["grounding_status"] == "insufficient_evidence"
    assert "Недостаточно информации" in body["answer"]
    assert body["egress"] == "none"


def test_router_classifies_table_question():
    r = client.post("/query/retrieve", json={"question": "Каково содержание метана по таблице?"})
    assert r.json()["route"] == "table"
