import os
import sys

# The dev venv may have FlagEmbedding/torch installed AND the BGE weights cached — in
# that environment 'auto' mode would LOAD real BGE-M3/reranker weights inside unit tests
# (slow, ~1.7GB RAM, forbidden on the 8GB target box; reset_embedder() between tests
# would even reload them per test). Block the import for the whole session: auto modes
# fall back to the deterministic stubs with a logged warning — exactly like a weightless
# offline machine. Tests that need FlagEmbedding fake it via monkeypatch.setitem(sys.modules, ...).
sys.modules["FlagEmbedding"] = None  # type: ignore[assignment]

# Force the safe OFFLINE profile for the whole test session BEFORE settings load.
# The repo .env is flipped to the real local stack (Ollama/BGE/Qdrant/Neo4j), so the
# suite must PIN (not setdefault) these: pydantic-settings gives os.environ priority
# over env_file values — verified by test_env_vars_override_env_file.
_OFFLINE_TEST_ENV = {
    "NO_NETWORK": "true",
    "INFERENCE_MODE": "remote",
    "EMBEDDER_MODE": "auto",
    "RERANKER_MODE": "auto",
    "INDEX_BACKEND": "memory",
    "GRAPH_BACKEND": "memory",
    "POSTGRES_DSN": "",
    "REDIS_URL": "",
    "QDRANT_URL": "",
    "NEO4J_URI": "",
    "MODEL_POLICY_PATH": os.path.join(os.path.dirname(__file__), "..", "..", "model_policy.yaml"),
}
os.environ.update(_OFFLINE_TEST_ENV)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_index():
    """Isolate the in-memory index + embedder + facts store between tests (process singletons)."""
    from app.settings import reset_settings
    from app.services.facts.store import reset_facts_store
    from app.services.gateway import reset_gateway
    from app.services.graph.store import reset_graph_store
    from app.services.indexing.embedder import reset_embedder
    from app.services.indexing.index import reset_index
    from app.services.rerank import reset_reranker

    def _reset_all():
        reset_settings()
        reset_gateway()
        reset_index()
        reset_embedder()
        reset_reranker()
        reset_facts_store()
        reset_graph_store()

    _reset_all()
    yield
    _reset_all()
