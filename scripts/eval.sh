#!/usr/bin/env bash
# Offline eval baseline ladder (BM25 / dense / hybrid / hybrid+rerank / full) on a tiny demo corpus.
# Prints the metrics table and writes reports/eval_<ts>.{json,md}. Needs the `ingest` extra.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
exec uv run --extra ingest python -m app.services.eval.run "$@"
