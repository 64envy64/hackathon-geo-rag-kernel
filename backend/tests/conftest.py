import os

# Force the safe offline profile for the whole test session BEFORE settings load.
os.environ.setdefault("NO_NETWORK", "true")
os.environ.setdefault("INFERENCE_MODE", "remote")
os.environ.setdefault("MODEL_POLICY_PATH", os.path.join(os.path.dirname(__file__), "..", "..", "model_policy.yaml"))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_index():
    """Isolate the in-memory index + embedder + facts store between tests (process singletons)."""
    from app.settings import reset_settings
    from app.services.facts.store import reset_facts_store
    from app.services.graph.store import reset_graph_store
    from app.services.indexing.embedder import reset_embedder
    from app.services.indexing.index import reset_index
    from app.services.rerank import reset_reranker

    def _reset_all():
        reset_settings()
        reset_index()
        reset_embedder()
        reset_reranker()
        reset_facts_store()
        reset_graph_store()

    _reset_all()
    yield
    _reset_all()
