#!/usr/bin/env bash
# Reproducible OCR bake-off. Needs the `ingest` extra (pymupdf/pillow/pytesseract).
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
exec uv run --extra ingest python -m app.services.ocr_bakeoff.run "$@"
