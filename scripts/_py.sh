# shellcheck shell=bash
# Resolve project Python (venv) and exports for host-side runs against Docker infra.
KERNEL_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/_env.sh
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"
export PYTHONPATH="${KERNEL_ROOT}/backend"
export PYTHONIOENCODING="${PYTHONIOENCODING:-utf-8}"
export PYTHONUTF8="${PYTHONUTF8:-1}"

if [[ -x "${KERNEL_ROOT}/.venv/Scripts/python.exe" ]]; then
  KERNEL_PY="${KERNEL_ROOT}/.venv/Scripts/python.exe"
elif [[ -x "${KERNEL_ROOT}/.venv/bin/python" ]]; then
  KERNEL_PY="${KERNEL_ROOT}/.venv/bin/python"
else
  KERNEL_PY="${KERNEL_PY:-python3}"
fi

kernel_py() {
  (cd "${KERNEL_ROOT}" && PYTHONPATH=backend "${KERNEL_PY}" "$@")
}

# Run a python invocation with optional uv extras, working WITH or WITHOUT uv.
#   kernel_run --extra ingest --extra stores python -m app.services.eval.real ...
# With uv present  -> `uv run --extra ... python ...` (jury path; pyproject extras honored).
# Without uv       -> the project .venv already has all extras installed, so run it directly,
#                     dropping uv-only tokens (`--extra NAME`, a leading `python`/`python3`).
kernel_run() {
  if command -v uv >/dev/null 2>&1; then
    (cd "${KERNEL_ROOT}" && uv run "$@")
    return $?
  fi
  local argv=("$@") out=() i=0
  while (( i < ${#argv[@]} )); do
    case "${argv[$i]}" in
      --extra) i=$((i + 2));;            # skip `--extra NAME`
      python|python3) i=$((i + 1));;     # `uv run python -m x` -> `-m x`
      *) out+=("${argv[$i]}"); i=$((i + 1));;
    esac
  done
  kernel_py "${out[@]}"
}

# Backward-compatible alias (older scripts referenced kernel_uv).
kernel_uv() { kernel_run "$@"; }

export POSTGRES_DSN="${POSTGRES_DSN:-postgresql+psycopg://kernel:kernel@localhost:5432/kernel}"
export REDIS_URL="${REDIS_URL:-redis://localhost:6379/0}"
export QDRANT_URL="${QDRANT_URL:-http://localhost:6333}"
export NEO4J_URI="${NEO4J_URI:-bolt://localhost:7687}"
export NEO4J_AUTH="${NEO4J_AUTH:-neo4j/kernelpass}"
export INDEX_BACKEND="${INDEX_BACKEND:-qdrant}"
export GRAPH_BACKEND="${GRAPH_BACKEND:-neo4j}"
export OCR_ROUTES_PATH="${OCR_ROUTES_PATH:-data/ocr_routes_eval.yaml}"
