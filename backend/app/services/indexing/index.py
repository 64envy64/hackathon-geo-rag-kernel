"""Hybrid vector index behind ONE protocol (IndexProtocol). InMemoryHybridIndex is the offline
reference (dense cosine + sparse dot, RRF k=60). QdrantHybridIndex is the real drop-in (named
vectors dense+sparse, server-side RRF, payload filters, payload-flip deactivation).

Both return uniform SearchHit objects so the retriever is backend-agnostic. Re-ingest is
atomic-friendly: upsert the new generation FIRST, then deactivate older index_versions (the doc
is never momentarily empty)."""
from __future__ import annotations

import uuid
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from app.logging_config import get_logger
from app.schemas.chunks import BBoxRef, Chunk

log = get_logger("index")

RRF_K = 60


def _point_id(chunk_id: str) -> str:
    """Qdrant requires uint or UUID point ids. Derive a DETERMINISTIC UUID from chunk_id so
    re-ingest overwrites the same point (the original chunk_id is also kept in the payload)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


class SearchHit(BaseModel):
    chunk_id: str
    doc_id: str
    page_number: int
    text: str = ""
    section_path: list[str] = Field(default_factory=list)
    bbox_refs: list[BBoxRef] = Field(default_factory=list)
    score: float = 0.0
    source: str = "hybrid"
    chunk_type: str = "text"   # text|table|figure_caption|formula|mixed — gates the numeric gate


@runtime_checkable
class IndexProtocol(Protocol):
    def upsert(self, chunks: list[Chunk], denses: list, sparses: list) -> int: ...
    def deactivate_document_except(self, doc_id: str, keep_generation: str) -> int: ...
    def count(self, only_active: bool = True, children_only: bool = True) -> int: ...
    def search(self, qdense, qsparse, k: int = 8, doc_ids: list[str] | None = None,
               tenant_id: str = "default", prefetch: int = 50, mode: str = "hybrid") -> list[SearchHit]: ...


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))  # vectors are L2-normalized


def _spdot(a: dict[int, float], b: dict[int, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(w * b.get(k, 0.0) for k, w in a.items())


def _rrf(rank_lists: list[list[str]], k: int = RRF_K) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranks in rank_lists:
        for pos, cid in enumerate(ranks):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + pos + 1)
    return scores


def _hit_from_chunk(chunk: Chunk, score: float) -> SearchHit:
    return SearchHit(chunk_id=chunk.chunk_id, doc_id=chunk.doc_id, page_number=chunk.page_start,
                     text=chunk.text, section_path=chunk.section_path, bbox_refs=chunk.bbox_refs,
                     score=round(score, 5), source="hybrid", chunk_type=chunk.chunk_type)


class _Item:
    __slots__ = ("chunk", "dense", "sparse", "active")

    def __init__(self, chunk: Chunk, dense, sparse):
        self.chunk = chunk
        self.dense = dense
        self.sparse = sparse
        self.active = True


class InMemoryHybridIndex:
    name = "in-memory-hybrid"

    def __init__(self):
        self._items: dict[str, _Item] = {}

    def upsert(self, chunks: list[Chunk], denses: list, sparses: list) -> int:
        for c, d, s in zip(chunks, denses, sparses):
            self._items[c.chunk_id] = _Item(c, d, s)
        return len(chunks)

    def deactivate_document_except(self, doc_id: str, keep_generation: str) -> int:
        n = 0
        for it in self._items.values():
            if it.chunk.doc_id == doc_id and it.active and it.chunk.generation_id != keep_generation:
                it.active = False
                n += 1
        return n

    def count(self, only_active: bool = True, children_only: bool = True) -> int:
        return sum(1 for it in self._items.values()
                   if (it.active or not only_active) and (it.chunk.is_child or not children_only))

    def search(self, qdense, qsparse, k: int = 8, doc_ids: list[str] | None = None,
               tenant_id: str = "default", prefetch: int = 50, mode: str = "hybrid") -> list[SearchHit]:
        cand = [it for it in self._items.values()
                if it.active and it.chunk.is_child and it.chunk.tenant_id == tenant_id
                and (not doc_ids or it.chunk.doc_id in doc_ids)]
        if not cand:
            return []
        if mode == "dense":   # ablation: dense-only (eval baseline)
            ranked = sorted(cand, key=lambda it: _cos(qdense, it.dense), reverse=True)[:k]
            return [_hit_from_chunk(it.chunk, round(_cos(qdense, it.dense), 5)) for it in ranked]
        if mode == "sparse":  # ablation: sparse/BM25-only (eval baseline)
            ranked = sorted(cand, key=lambda it: _spdot(qsparse, it.sparse), reverse=True)[:k]
            return [_hit_from_chunk(it.chunk, round(_spdot(qsparse, it.sparse), 5)) for it in ranked]
        dense_ranked = sorted(cand, key=lambda it: _cos(qdense, it.dense), reverse=True)[:prefetch]
        sparse_ranked = sorted(cand, key=lambda it: _spdot(qsparse, it.sparse), reverse=True)[:prefetch]
        fused = _rrf([[it.chunk.chunk_id for it in dense_ranked],
                      [it.chunk.chunk_id for it in sparse_ranked]])
        top = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[:k]
        return [_hit_from_chunk(self._items[cid].chunk, score) for cid, score in top]


class QdrantHybridIndex:  # pragma: no cover - needs qdrant-client + a running Qdrant (verify live)
    name = "qdrant-hybrid"

    def __init__(self, url: str | None = None, collection: str = "chunks", dense_dim: int = 1024,
                 location: str | None = None):
        from qdrant_client import QdrantClient  # type: ignore
        from qdrant_client.models import Distance, Modifier, SparseVectorParams, VectorParams
        # location=":memory:" for tests; url for a real server. dense_dim MUST match the embedder.
        self.c = QdrantClient(location=location) if location else QdrantClient(url=url)
        self.collection = collection
        self.dense_dim = dense_dim

        def _create() -> None:
            self.c.create_collection(
                collection,
                vectors_config={"dense": VectorParams(size=dense_dim, distance=Distance.COSINE)},
                sparse_vectors_config={"lexical": SparseVectorParams(modifier=Modifier.NONE)},
            )

        if not self.c.collection_exists(collection):
            _create()
        else:
            # Embedder-dim consistency guard: a stale collection (e.g. stub dim=64 vs BGE-M3
            # dim=1024) is recreated WITH a warning ONLY if it holds no points; otherwise
            # fail with an actionable message — never silently drop indexed data.
            existing = self.c.get_collection(collection).config.params.vectors["dense"].size
            if existing != dense_dim:
                n_points = self.c.count(collection).count
                if n_points == 0:
                    log.warning("qdrant_collection_recreated", collection=collection,
                                old_dim=existing, new_dim=dense_dim,
                                reason="empty collection with stale dense dim")
                    self.c.delete_collection(collection)
                    _create()
                else:
                    raise ValueError(
                        f"Qdrant collection '{collection}' dense dim {existing} != embedder dim "
                        f"{dense_dim} and it holds {n_points} points — refusing to recreate. "
                        "Fix EMBEDDER_MODE to the model that built it, or delete/re-ingest the "
                        "collection explicitly.")

    def upsert(self, chunks, denses, sparses) -> int:
        from qdrant_client.models import PointStruct, SparseVector
        pts = []
        for c, d, s in zip(chunks, denses, sparses):
            pts.append(PointStruct(
                id=_point_id(c.chunk_id),   # deterministic UUID; chunk_id kept in payload
                vector={"dense": d, "lexical": SparseVector(indices=list(s), values=list(s.values()))},
                payload={"chunk_id": c.chunk_id, "doc_id": c.doc_id, "tenant_id": c.tenant_id,
                         "page_start": c.page_start, "page_end": c.page_end, "chunk_type": c.chunk_type,
                         "is_child": c.is_child, "is_active": True, "index_version": c.index_version,
                         "generation_id": c.generation_id, "section_path": c.section_path, "text": c.text,
                         "bbox_refs": [r.model_dump() for r in c.bbox_refs]}))
        self.c.upsert(self.collection, pts)
        return len(pts)

    def _filter(self, doc_ids, tenant_id, active=True, child=True):
        from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue
        must = [FieldCondition(key="tenant_id", match=MatchValue(value=tenant_id)),
                FieldCondition(key="is_active", match=MatchValue(value=active)),
                FieldCondition(key="is_child", match=MatchValue(value=child))]
        if doc_ids:
            must.append(FieldCondition(key="doc_id", match=MatchAny(any=list(doc_ids))))
        return Filter(must=must)

    def search(self, qdense, qsparse, k=8, doc_ids=None, tenant_id="default", prefetch=50, mode="hybrid"):
        from qdrant_client.models import Fusion, FusionQuery, Prefetch, SparseVector
        flt = self._filter(doc_ids, tenant_id)
        sparse_vec = SparseVector(indices=list(qsparse), values=list(qsparse.values()))
        if mode == "dense":
            res = self.c.query_points(self.collection, query=qdense, using="dense", limit=k,
                                      query_filter=flt, with_payload=True)
        elif mode == "sparse":
            res = self.c.query_points(self.collection, query=sparse_vec, using="lexical", limit=k,
                                      query_filter=flt, with_payload=True)
        else:
            res = self.c.query_points(
                self.collection,
                prefetch=[Prefetch(query=qdense, using="dense", limit=prefetch, filter=flt),
                          Prefetch(query=sparse_vec, using="lexical", limit=prefetch, filter=flt)],
                query=FusionQuery(fusion=Fusion.RRF), limit=k, with_payload=True)
        hits = []
        for p in res.points:
            pl = p.payload or {}
            hits.append(SearchHit(chunk_id=pl.get("chunk_id", str(p.id)), doc_id=pl.get("doc_id", ""),
                                  page_number=pl.get("page_start", 0), text=pl.get("text", ""),
                                  section_path=pl.get("section_path", []),
                                  bbox_refs=[BBoxRef(**r) for r in pl.get("bbox_refs", [])],
                                  score=p.score, source="hybrid",
                                  chunk_type=pl.get("chunk_type", "text")))
        return hits

    def deactivate_document_except(self, doc_id, keep_generation) -> int:
        from qdrant_client.models import (FieldCondition, Filter, MatchExcept, MatchValue)
        flt = Filter(must=[FieldCondition(key="doc_id", match=MatchValue(value=doc_id)),
                           FieldCondition(key="generation_id", match=MatchExcept(**{"except": [keep_generation]}))])
        self.c.set_payload(self.collection, payload={"is_active": False}, points=flt)
        return -1  # count not cheaply known; Qdrant applies the flip server-side

    def count(self, only_active=True, children_only=True) -> int:
        from qdrant_client.models import FieldCondition, Filter, MatchValue
        must = []
        if only_active:
            must.append(FieldCondition(key="is_active", match=MatchValue(value=True)))
        if children_only:
            must.append(FieldCondition(key="is_child", match=MatchValue(value=True)))
        return self.c.count(self.collection, count_filter=Filter(must=must) if must else None).count

    def close(self) -> None:
        self.c.close()


_index: IndexProtocol | None = None


def get_index() -> IndexProtocol:
    """Backend selected by settings.index_backend. qdrant is fail-closed: if requested but the
    client/server is unavailable, it raises an ACTIONABLE error rather than silently using
    in-memory."""
    global _index
    if _index is None:
        from app.settings import get_settings
        s = get_settings()
        if s.index_backend == "qdrant":
            url = s.qdrant_url or "http://localhost:6333"
            try:
                from qdrant_client import QdrantClient  # noqa: F401 — presence check
            except ImportError as exc:
                raise RuntimeError(
                    "INDEX_BACKEND=qdrant requires the 'stores' extra "
                    "(uv sync --extra stores), or set INDEX_BACKEND=memory.") from exc
            from .embedder import get_embedder
            try:
                _index = QdrantHybridIndex(url=url, dense_dim=get_embedder().dim)
            except ValueError:
                raise   # dim-mismatch guard already carries an actionable message
            except Exception as exc:
                raise RuntimeError(
                    f"INDEX_BACKEND=qdrant but Qdrant at {url} is unavailable: {exc}. Start it "
                    "(docker compose --profile remote up -d qdrant) or set INDEX_BACKEND=memory."
                ) from exc
        else:
            _index = InMemoryHybridIndex()
    return _index


def reset_index() -> None:
    global _index
    _index = None


def close_index() -> None:
    """App shutdown: close backend clients (Qdrant), then drop the singleton."""
    global _index
    if _index is not None and hasattr(_index, "close"):
        _index.close()
    _index = None
