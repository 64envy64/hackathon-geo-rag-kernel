#!/usr/bin/env bash
# Scenario benchmark — the 3 TZ §8.2 demo scenarios (+ honest refusal), FULL pipeline vs BM25
# baseline, with real cited answers. Run after the eval corpus is ingested.
#   bash scripts/scenario_benchmark.sh
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_py.sh
source "$(dirname "$0")/_py.sh"

first_existing() { for p in "$@"; do [[ -f "$p" ]] && { echo "$p"; return; }; done; }
Q="$(first_existing eval_questions.jsonl ../eval_questions.jsonl)"
D="$(first_existing eval_documents.yaml ../eval_documents.yaml)"

kernel_run --extra ingest --extra stores --extra embed \
  python -m app.services.eval.scenario_benchmark --questions "$Q" --docs "$D" "$@"
