"""Reranker behind a small protocol.

`fast` queries stay RRF-only. `accurate` queries rerank at most 20 RRF candidates with a
cross-encoder. The offline skeleton uses StubReranker (deterministic lexical scorer) so tests
and demos still run without GPU/weights/network; strict BGE mode fails closed.
"""
from __future__ import annotations

import re
from typing import Protocol, runtime_checkable

from app.logging_config import get_logger
from app.schemas.query import RetrievedChunk


@runtime_checkable
class RerankerProtocol(Protocol):
    model_id: str

    def rerank(self, question: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]: ...


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").lower())


def _reranked_source(source: str) -> str:
    return f"{source or 'hybrid'}+rerank"


def _score_list(raw_scores) -> list[float]:
    """FlagEmbedding may return a list, numpy array, torch tensor, or scalar."""
    try:
        return [float(x) for x in raw_scores]
    except TypeError:
        return [float(raw_scores)]


def _fp16_ok() -> bool:
    """fp16 only on CUDA — on CPU it is unsupported/slow, so load full precision."""
    try:
        import torch  # type: ignore
        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        return False


class StubReranker:
    """Deterministic lexical cross-encoder stand-in.

    It is deliberately simple but not a no-op: exact token overlap and phrase presence move
    relevant chunks upward, which lets integration tests prove that the rerank step is wired.
    """

    model_id = "stub-reranker-lexical"

    def rerank(self, question: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        qtokens = set(_tokens(question))
        qphrase = " ".join(_tokens(question))

        def score(c: RetrievedChunk) -> float:
            text = c.text or c.text_preview
            ttokens = set(_tokens(text))
            overlap = len(qtokens & ttokens)
            denom = len(qtokens) or 1
            phrase_bonus = 1.0 if qphrase and qphrase in " ".join(_tokens(text)) else 0.0
            # RRF is a tie-breaker here, not the ranking signal; cap it so lexical relevance can
            # actually move a low-RRF candidate upward in offline tests/demos.
            rrf_tiebreak = min(max(c.score, 0.0) * 0.001, 0.05)
            return round((overlap / denom) + phrase_bonus + rrf_tiebreak, 6)

        ranked: list[RetrievedChunk] = []
        for c in candidates:
            ranked.append(c.model_copy(update={"score": score(c), "source": _reranked_source(c.source)}))
        return sorted(ranked, key=lambda c: (-c.score, c.chunk_id))


class BGEReranker:  # pragma: no cover - requires FlagEmbedding + model weights
    model_id = "BAAI/bge-reranker-v2-m3"

    def __init__(self):
        from FlagEmbedding import FlagReranker  # type: ignore
        self._m = FlagReranker(self.model_id, use_fp16=_fp16_ok())

    def rerank(self, question: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        if not candidates:
            return []
        pairs = [[question, c.text or c.text_preview] for c in candidates]
        raw_scores = _score_list(self._m.compute_score(pairs, normalize=True))
        if len(raw_scores) != len(candidates):
            raise RuntimeError(
                f"{self.model_id} returned {len(raw_scores)} scores for {len(candidates)} candidates"
            )
        ranked = [
            c.model_copy(update={"score": float(score), "source": _reranked_source(c.source)})
            for c, score in zip(candidates, raw_scores)
        ]
        return sorted(ranked, key=lambda c: (-c.score, c.chunk_id))


class AutoFallbackReranker:
    """Auto mode wrapper: start with a real reranker, but if the provider/model fails at
    inference time (not just at load time), switch to the deterministic stub for the rest
    of the process. Strict mode still uses BGEReranker directly and fails closed."""

    def __init__(self, primary: RerankerProtocol):
        self._impl = primary

    @property
    def model_id(self) -> str:
        return self._impl.model_id

    def rerank(self, question: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        try:
            return self._impl.rerank(question, candidates)
        except Exception as exc:  # noqa: BLE001
            get_logger("reranker").warning("bge_reranker_runtime_fallback_stub",
                                           model_id=self._impl.model_id, error=str(exc))
            self._impl = StubReranker()
            return self._impl.rerank(question, candidates)


_reranker: RerankerProtocol | None = None


def get_reranker() -> RerankerProtocol:
    """Mode from settings.reranker_mode: stub | bge-reranker-v2-m3 | auto.

    - stub: deterministic offline scorer.
    - bge-reranker-v2-m3: strict; raises if weights/deps cannot load.
    - auto: tries BGE, falls back to stub with an explicit warning.
    """
    global _reranker
    if _reranker is None:
        from app.settings import get_settings
        mode = get_settings().reranker_mode
        if mode == "stub":
            _reranker = StubReranker()
        elif mode == "bge-reranker-v2-m3":
            _reranker = BGEReranker()
        elif mode == "auto":
            try:
                _reranker = AutoFallbackReranker(BGEReranker())
            except Exception as exc:  # noqa: BLE001
                get_logger("reranker").warning("bge_reranker_unavailable_fallback_stub",
                                               error=str(exc))
                _reranker = StubReranker()
        else:
            raise ValueError(f"Unknown reranker_mode={mode!r}; expected auto|stub|bge-reranker-v2-m3")
    return _reranker


def reset_reranker() -> None:
    global _reranker
    _reranker = None
