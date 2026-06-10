#!/usr/bin/env bash
# OCR bake-off inside the backend image (Tesseract+rus preinstalled). Use when the host
# has no tesseract on PATH (typical Windows dev box before winget install).
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_env.sh
source "$(dirname "$0")/_env.sh"

bash scripts/fetch_corpus.sh || true
bash scripts/fetch_samples.sh || true

mkdir -p reports data/corpus data/samples

echo "Running bake-off in Docker (tesseract-ocr-rus in image)..."
docker compose --profile remote run --rm \
  -v "${PWD}/reports:/app/reports" \
  -v "${PWD}/data:/app/data" \
  backend \
  python -m app.services.ocr_bakeoff.run --write-routes "$@"
