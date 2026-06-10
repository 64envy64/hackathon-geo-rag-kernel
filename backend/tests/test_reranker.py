from __future__ import annotations

import sys

from app.schemas.query import QueryMode, QueryRequest, RetrievedChunk
from app.services.indexing.index import SearchHit
from app.services.rerank.reranker import AutoFallbackReranker, StubReranker, _score_list


class _FakeEmbedder:
    model_id = "fake-embedder"
    dim = 3

    def embed_query(self, _text: str):
        return [1.0, 0.0, 0.0], {1: 1.0}


class _FakeIndex:
    def __init__(self, n: int = 30):
        self.n = n
        self.seen_k = 0

    def search(self, _qd, _qs, k: int = 8, doc_ids=None, tenant_id: str = "default",
               prefetch: int = 50, mode: str = "hybrid"):
        self.seen_k = k
        return [
            SearchHit(
                chunk_id=f"c{i:02}",
                doc_id="doc",
                page_number=1,
                text=f"candidate {i}",
                score=float(self.n - i),
                source="hybrid",
            )
            for i in range(self.n)
        ][:k]


class _FakeReranker:
    model_id = "fake-reranker"

    def __init__(self):
        self.seen: list[RetrievedChunk] = []

    def rerank(self, _question: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        self.seen = list(candidates)
        # Prove the retriever uses the reranked order, not the original index order.
        return [
            c.model_copy(update={"score": 1000.0 + i, "source": f"{c.source}+rerank"})
            for i, c in enumerate(reversed(candidates))
        ]


class _FailingReranker:
    model_id = "broken-cross-encoder"
    calls = 0

    def rerank(self, _question: str, _candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        self.calls += 1
        raise AttributeError("tokenizer API drift")


def test_stub_reranker_is_not_noop_and_preserves_trace_source():
    poor = RetrievedChunk(chunk_id="bad", doc_id="d", page_number=1, score=99.0,
                          text="давление и температура")
    good = RetrievedChunk(chunk_id="good", doc_id="d", page_number=1, score=0.0,
                          text="пористость коллектора составляет 18 процентов")
    ranked = StubReranker().rerank("какая пористость коллектора", [poor, good])
    assert ranked[0].chunk_id == "good"
    assert ranked[0].source == "hybrid+rerank"
    assert ranked[0].score > ranked[1].score


def test_score_list_accepts_scalar_and_iterables():
    assert _score_list(0.25) == [0.25]
    assert _score_list((0.1, "0.2")) == [0.1, 0.2]


def test_bge_reranker_fails_closed_on_score_count_mismatch(monkeypatch):
    import pytest

    from app.services.rerank import reranker as reranker_mod

    class BadFlagReranker:
        def __init__(self, *_args, **_kwargs):
            pass

        def compute_score(self, _pairs, normalize=True):
            return [0.7]  # one score for two candidates -> provider/API contract drift

    monkeypatch.setitem(sys.modules, "FlagEmbedding", type(
        "FlagEmbeddingModule", (), {"FlagReranker": BadFlagReranker},
    ))
    r = reranker_mod.BGEReranker()
    candidates = [
        RetrievedChunk(chunk_id="a", doc_id="d", page_number=1, score=0.0, text="a"),
        RetrievedChunk(chunk_id="b", doc_id="d", page_number=1, score=0.0, text="b"),
    ]
    with pytest.raises(RuntimeError, match="returned 1 scores for 2 candidates"):
        r.rerank("q", candidates)


def test_accurate_mode_reranks_at_most_twenty_candidates(monkeypatch):
    from app.services.retrieval import retriever

    fake_index = _FakeIndex(n=30)
    fake_reranker = _FakeReranker()
    monkeypatch.setenv("RERANKER_MODE", "stub")
    monkeypatch.setattr(retriever, "get_embedder", lambda: _FakeEmbedder())
    monkeypatch.setattr(retriever, "get_index", lambda: fake_index)
    monkeypatch.setattr(retriever, "get_reranker", lambda: fake_reranker)

    trace = retriever.retrieve(QueryRequest(question="пористость", mode=QueryMode.accurate, top_k=5))

    assert fake_index.seen_k == 20
    assert len(fake_reranker.seen) == 20
    assert trace.retrieved == 20
    assert trace.reranked == 20
    assert trace.reranker_model_id == "fake-reranker"
    assert trace.rerank_candidate_cap == 20
    assert len(trace.candidates) == 5
    assert trace.candidates[0].chunk_id == "c19"
    assert all(c.source == "hybrid+rerank" for c in trace.candidates)


def test_fast_and_auto_modes_do_not_call_reranker(monkeypatch):
    from app.services.retrieval import retriever

    fake_index = _FakeIndex(n=30)
    monkeypatch.setattr(retriever, "get_embedder", lambda: _FakeEmbedder())
    monkeypatch.setattr(retriever, "get_index", lambda: fake_index)
    monkeypatch.setattr(
        retriever,
        "get_reranker",
        lambda: (_ for _ in ()).throw(AssertionError("reranker must not be called")),
    )

    for mode in (QueryMode.fast, QueryMode.auto):
        trace = retriever.retrieve(QueryRequest(question="пористость", mode=mode, top_k=7))
        assert fake_index.seen_k == 7
        assert trace.reranked == 0
        assert trace.reranker_model_id == ""
        assert trace.rerank_candidate_cap == 0
        assert len(trace.candidates) == 7


def test_accurate_mode_respects_lower_configured_cap(monkeypatch):
    from app.services.retrieval import retriever

    fake_index = _FakeIndex(n=30)
    fake_reranker = _FakeReranker()
    monkeypatch.setenv("RERANK_CANDIDATE_CAP", "3")
    monkeypatch.setattr(retriever, "get_embedder", lambda: _FakeEmbedder())
    monkeypatch.setattr(retriever, "get_index", lambda: fake_index)
    monkeypatch.setattr(retriever, "get_reranker", lambda: fake_reranker)

    trace = retriever.retrieve(QueryRequest(question="пористость", mode=QueryMode.accurate, top_k=8))

    assert fake_index.seen_k == 3
    assert len(fake_reranker.seen) == 3
    assert trace.reranked == 3
    assert trace.rerank_candidate_cap == 3
    assert len(trace.candidates) == 3


def test_auto_reranker_runtime_error_falls_back_to_stub(monkeypatch):
    from app.services.retrieval import retriever

    fake_index = _FakeIndex(n=3)
    monkeypatch.setenv("RERANKER_MODE", "auto")
    monkeypatch.setattr(retriever, "get_embedder", lambda: _FakeEmbedder())
    monkeypatch.setattr(retriever, "get_index", lambda: fake_index)
    monkeypatch.setattr(retriever, "get_reranker", lambda: _FailingReranker())

    trace = retriever.retrieve(QueryRequest(question="candidate 2", mode=QueryMode.accurate, top_k=2))

    assert trace.reranked == 3
    assert trace.reranker_model_id == "stub-reranker-lexical"
    assert all(c.source == "hybrid+rerank" for c in trace.candidates)


def test_auto_fallback_reranker_switches_once_after_runtime_error():
    primary = _FailingReranker()
    wrapper = AutoFallbackReranker(primary)
    candidates = [RetrievedChunk(chunk_id="a", doc_id="d", page_number=1, score=0.0,
                                 text="пористость 12 процентов")]

    first = wrapper.rerank("пористость", candidates)
    second = wrapper.rerank("пористость", candidates)

    assert primary.calls == 1
    assert wrapper.model_id == "stub-reranker-lexical"
    assert first[0].source == "hybrid+rerank"
    assert second[0].source == "hybrid+rerank"


def test_strict_reranker_runtime_error_raises(monkeypatch):
    import pytest

    from app.services.retrieval import retriever

    monkeypatch.setenv("RERANKER_MODE", "bge-reranker-v2-m3")
    monkeypatch.setattr(retriever, "get_embedder", lambda: _FakeEmbedder())
    monkeypatch.setattr(retriever, "get_index", lambda: _FakeIndex(n=3))
    monkeypatch.setattr(retriever, "get_reranker", lambda: _FailingReranker())

    with pytest.raises(AttributeError, match="tokenizer API drift"):
        retriever.retrieve(QueryRequest(question="candidate", mode=QueryMode.accurate, top_k=2))
