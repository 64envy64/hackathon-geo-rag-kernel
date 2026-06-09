"""Embedder behind one interface. StubEmbedder is deterministic & offline (hashing trick) so
the whole retrieval path runs with no GPU/weights — lexical overlap still produces meaningful
similarity. BGEM3Embedder (dense+sparse from one model) is the real default when installed."""
from __future__ import annotations

import hashlib
import math
import re

DenseVec = list[float]
SparseVec = dict[int, float]


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").lower())


def _h(token: str) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest(), "big")


class StubEmbedder:
    model_id = "stub-hash-64"
    dim = 64

    def embed(self, texts: list[str]) -> tuple[list[DenseVec], list[SparseVec]]:
        dense, sparse = [], []
        for t in texts:
            v = [0.0] * self.dim
            sp: SparseVec = {}
            for w in _tokens(t):
                hh = _h(w)
                v[hh % self.dim] += 1.0
                tid = hh % (2 ** 31)
                sp[tid] = sp.get(tid, 0.0) + 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            dense.append([x / n for x in v])
            sparse.append(sp)
        return dense, sparse

    def embed_query(self, text: str) -> tuple[DenseVec, SparseVec]:
        d, s = self.embed([text])
        return d[0], s[0]


def _fp16_ok() -> bool:
    """fp16 only on CUDA — on CPU it is unsupported/slow, so load full precision."""
    try:
        import torch  # type: ignore
        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001 — torch absent -> let the model default to CPU fp32
        return False


class BGEM3Embedder:  # pragma: no cover - needs FlagEmbedding + weights
    model_id = "BAAI/bge-m3"
    dim = 1024

    def __init__(self):
        from FlagEmbedding import BGEM3FlagModel  # type: ignore
        self._m = BGEM3FlagModel("BAAI/bge-m3", use_fp16=_fp16_ok())

    def embed(self, texts: list[str]) -> tuple[list[DenseVec], list[SparseVec]]:
        out = self._m.encode(texts, return_dense=True, return_sparse=True, return_colbert_vecs=False)
        dense = [list(map(float, v)) for v in out["dense_vecs"]]
        sparse = [{int(k): float(v) for k, v in d.items()} for d in out["lexical_weights"]]
        return dense, sparse

    def embed_query(self, text: str) -> tuple[DenseVec, SparseVec]:
        d, s = self.embed([text])
        return d[0], s[0]


_embedder = None


def get_embedder():
    """Mode from settings.embedder_mode: stub | bge-m3 | auto.
    - stub:   always StubEmbedder.
    - bge-m3: STRICT — raise if BGE-M3 cannot load (no silent stub in prod/demo).
    - auto:   try BGE-M3, fall back to stub with a WARNING (offline-friendly)."""
    global _embedder
    if _embedder is None:
        from app.settings import get_settings
        mode = get_settings().embedder_mode
        if mode == "stub":
            _embedder = StubEmbedder()
        elif mode == "bge-m3":
            _embedder = BGEM3Embedder()  # fail-closed: propagate the error
        else:
            try:
                _embedder = BGEM3Embedder()
            except Exception as exc:  # noqa: BLE001
                from app.logging_config import get_logger
                get_logger("embedder").warning("bge_m3_unavailable_fallback_stub", error=str(exc))
                _embedder = StubEmbedder()
    return _embedder


def reset_embedder() -> None:
    global _embedder
    _embedder = None
