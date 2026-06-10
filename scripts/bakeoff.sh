#!/usr/bin/env bash
# Reproducible OCR bake-off. Needs the `ingest` extra (pymupdf/pillow/pytesseract).
# On Windows without Tesseract on PATH, use: bash scripts/bakeoff_docker.sh
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_py.sh
source "$(dirname "$0")/_py.sh"

bash scripts/fetch_corpus.sh || true
bash scripts/fetch_samples.sh || true

if ! command -v tesseract >/dev/null 2>&1 && [[ -z "${TESSERACT_CMD:-}" ]]; then
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    echo "tesseract not on PATH — delegating to bakeoff_docker.sh"
    exec bash scripts/bakeoff_docker.sh "$@"
  fi
fi

kernel_run --extra ingest --extra parse python -m app.services.ocr_bakeoff.run --write-routes "$@"
