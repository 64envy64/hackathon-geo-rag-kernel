#!/usr/bin/env bash
# Remove runtime artifacts before archiving/committing. Keeps source, reports/, gold, manifest.
set -euo pipefail
cd "$(dirname "$0")/.."

rm -rf .venv build dist ./*.egg-info .pytest_cache .ruff_cache
find . -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
rm -rf data/uploads/* data/rendered/* data/eval/ocr_pages_rendered/* 2>/dev/null || true

echo "cleaned: .venv, caches, build/dist, rendered pages, uploads"
echo "kept: source, reports/, data/eval/ocr_gold/, data/eval/ocr_pages.yaml"
