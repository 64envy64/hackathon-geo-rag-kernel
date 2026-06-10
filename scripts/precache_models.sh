#!/usr/bin/env bash
# Pre-download open-weight retrieval weights (BGE-M3 + reranker) before demo/eval.
# Run once on the jury laptop with network; avoids first-query timeout.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_py.sh
source "$(dirname "$0")/_py.sh"

export EMBEDDER_MODE="${EMBEDDER_MODE:-bge-m3}"
export RERANKER_MODE="${RERANKER_MODE:-bge-reranker-v2-m3}"

echo "Pre-caching embedder ($EMBEDDER_MODE) and reranker ($RERANKER_MODE)..."
kernel_run --extra embed python - <<'PY'
from app.services.indexing.embedder import get_embedder, reset_embedder
from app.services.rerank.reranker import get_reranker, reset_reranker

reset_embedder()
reset_reranker()
emb = get_embedder()
rr = get_reranker()
emb.embed_query("тест кириллицы")
if hasattr(rr, "rerank"):
    from app.schemas.query import RetrievedChunk
    rr.rerank("тест", [RetrievedChunk(chunk_id="c1", doc_id="d", page_number=1, text="тест", score=1.0)])
print(f"embedder: {emb.model_id}")
print(f"reranker: {rr.model_id}")
print("precache: ok")
PY
