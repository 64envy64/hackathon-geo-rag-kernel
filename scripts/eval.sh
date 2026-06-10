#!/usr/bin/env bash
# Eval baseline ladder (BM25 / dense / hybrid / hybrid+rerank / full).
#   bash scripts/eval.sh                       # auto: real prepared set if present, else demo corpus
#   bash scripts/eval.sh --baselines full      # only the full rung (fast smoke)
#   bash scripts/eval.sh --questions X --docs Y # explicit set
# The prepared eval set ships in the repo root (eval_questions.jsonl / eval_documents.yaml);
# the parent-dir copy (dev layout) is used as a fallback.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_py.sh
source "$(dirname "$0")/_py.sh"

first_existing() { for p in "$@"; do [[ -f "$p" ]] && { echo "$p"; return; }; done; }

ARGS=("$@")
if [[ " $* " != *" --questions "* && " $* " != *" --docs "* ]]; then
  Q="$(first_existing eval_questions.jsonl ../eval_questions.jsonl)"
  D="$(first_existing eval_documents.yaml ../eval_documents.yaml)"
  if [[ -n "$Q" && -n "$D" ]]; then
    ARGS=(--questions "$Q" --docs "$D" "$@")
  fi
fi

if [[ " ${ARGS[*]} " == *" --questions "* || " ${ARGS[*]} " == *" --docs "* ]]; then
  kernel_run --extra ingest --extra stores --extra embed python -m app.services.eval.real "${ARGS[@]}"
  exit $?
fi
kernel_run --extra ingest python -m app.services.eval.run "${ARGS[@]}"
