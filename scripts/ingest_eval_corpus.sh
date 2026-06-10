#!/usr/bin/env bash
# Ingest full eval corpus (A + B textbooks + REPORT) for jury eval without --only REPORT.
# Uses ocr_routes_eval.yaml (no slow figure_vlm) for bulk ingest; switch to ocr_routes.yaml for hero demo.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_py.sh
source "$(dirname "$0")/_py.sh"

bash scripts/fetch_corpus.sh
bash scripts/fetch_samples.sh

export OCR_ROUTES_PATH="${OCR_ROUTES_PATH:-data/ocr_routes_eval.yaml}"
EXTRA=(--extra ingest --extra stores --extra embed)

# Page caps (0 = full document). Defaults cover every gold page in eval_questions.jsonl
# (A max gold page 104, B max gold page 273) while keeping CPU OCR tractable. Override with
# RENDER_MAX_PAGES_A=0 etc. for the full corpus.
A_MAX="${RENDER_MAX_PAGES_A:-110}"
B_MAX="${RENDER_MAX_PAGES_B:-275}"
REPORT_MAX="${RENDER_MAX_PAGES_REPORT:-0}"

ingest() {
  local label="$1" path="$2" max="$3"
  echo ""
  echo "== ingest $label: $path (RENDER_MAX_PAGES=${max}) =="
  RENDER_MAX_PAGES="$max" kernel_run "${EXTRA[@]}" python -m app.services.ingest.cli "$path"
}

ingest A "data/corpus/geokniga-geologiya-i-geohimiya-nefti-i-gaza.img.pdf" "$A_MAX"
ingest B "data/corpus/geokniga-geologiya-i-geohimiya-nefti-i-gaza_6.img.pdf" "$B_MAX"
ingest REPORT "data/samples/ngtp_36_2015_palyanovskoye_bazhenov.pdf" "$REPORT_MAX"

echo ""
echo "Corpus ingest complete. Full A+B on CPU OCR may take hours — plan ahead."
echo "Eval: bash scripts/eval.sh --questions ../eval_questions.jsonl --docs ../eval_documents.yaml"
