#!/usr/bin/env bash
# Compliance + quality audit. Run from repo root: bash scripts/audit.sh
set -uo pipefail
cd "$(dirname "$0")/.."

FAIL=0
section() { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }

FORBIDDEN_PKGS='openai|anthropic|langchain.*|cohere|google-generativeai|gpt-oss|mistralai|vllm|ragas'
# catches indented AND mid-line (`; import x`) forbidden imports
FORBIDDEN_IMPORTS='(^|;)[[:space:]]*(import|from)[[:space:]]+(openai|anthropic|cohere|google\.generativeai|mistralai|vllm|ragas|langchain)'

section "ruff"
uv run --extra dev ruff check . && echo "ruff: clean" || FAIL=1

section "pytest (incl. ingest: render + real-OCR end-to-end; stores: live Qdrant :memory:)"
uv run --extra dev --extra ingest --extra stores pytest -q || FAIL=1

section "forbidden source imports"
if grep -rnE "$FORBIDDEN_IMPORTS" backend/ ; then
  echo "FAIL: forbidden import found"; FAIL=1
else
  echo "clean: no forbidden SDK imports"
fi

section "forbidden packages in uv.lock (compliance)"
if [ -f uv.lock ]; then
  if grep -nE "^name = \"($FORBIDDEN_PKGS)\"" uv.lock ; then
    echo "FAIL: forbidden package in lock"; FAIL=1
  else
    echo "clean: lock has no forbidden packages"
  fi
else
  echo "warn: no uv.lock (run 'uv lock')"
fi

section "wheel build"
uv build --wheel >/dev/null 2>&1 && echo "build: ok" || { echo "build: FAIL"; FAIL=1; }

section "RESULT"
if [ "$FAIL" -eq 0 ]; then echo -e "\033[32mAUDIT PASS\033[0m"; else echo -e "\033[31mAUDIT FAIL\033[0m"; fi
exit $FAIL
