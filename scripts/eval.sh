#!/usr/bin/env bash
# Eval baseline ladder (BM25 / dense / hybrid / hybrid+rerank / full).
# No args: offline tiny demo corpus.
# With --questions/--docs: real prepared eval set over actually ingested aliases.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
if [[ " $* " == *" --questions "* || " $* " == *" --docs "* ]]; then
  exec uv run --extra ingest python -m app.services.eval.real "$@"
fi
exec uv run --extra ingest python -m app.services.eval.run "$@"
