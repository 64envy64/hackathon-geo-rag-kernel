#!/usr/bin/env bash
# Full jury acceptance: unit tests → OCR bake-off → ingest A+B+REPORT → 5-rung eval ladder.
# Writes reports/benchmark_latest.{md,json} for the presentation slide.
#
# Env overrides:
#   JURY_MAX_PAGES_A=110   JURY_MAX_PAGES_B=275   (eval gold page coverage; 0 = full doc)
#   NO_NETWORK=false OPENROUTER_API_KEY=...         (live LLM content metrics)
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_env.sh
source "$(dirname "$0")/_env.sh"
# shellcheck source=scripts/_py.sh
source "$(dirname "$0")/_py.sh"

JURY_MAX_PAGES_A="${JURY_MAX_PAGES_A:-110}"
JURY_MAX_PAGES_B="${JURY_MAX_PAGES_B:-275}"
JURY_MAX_PAGES_REPORT="${JURY_MAX_PAGES_REPORT:-0}"

echo "== 0/6 infra (docker) =="
export COMPOSE_PROFILES=remote
docker compose up -d postgres redis qdrant neo4j
sleep 3

echo "== 1/6 pytest (audit subset) =="
kernel_py -m pytest backend/tests -q --tb=line

echo "== 2/6 fetch corpus + bake-off =="
bash scripts/fetch_corpus.sh
bash scripts/fetch_samples.sh
bash scripts/bakeoff_docker.sh

echo "== 3/6 reset stores =="
bash scripts/reset_corpus.sh --yes

echo "== 4/6 ingest eval corpus (A max=${JURY_MAX_PAGES_A}, B max=${JURY_MAX_PAGES_B}) =="
export OCR_ROUTES_PATH=data/ocr_routes_eval.yaml
ingest_one() {
  local label="$1" path="$2" max="$3"
  echo ""
  echo "--- ingest ${label} (RENDER_MAX_PAGES=${max}) ---"
  export RENDER_MAX_PAGES="$max"
  kernel_py -m app.services.ingest.cli "$path"
}

ingest_one A "data/corpus/geokniga-geologiya-i-geohimiya-nefti-i-gaza.img.pdf" "$JURY_MAX_PAGES_A"
ingest_one B "data/corpus/geokniga-geologiya-i-geohimiya-nefti-i-gaza_6.img.pdf" "$JURY_MAX_PAGES_B"
ingest_one REPORT "data/samples/ngtp_36_2015_palyanovskoye_bazhenov.pdf" "$JURY_MAX_PAGES_REPORT"

echo "== 5/6 eval ladder (5 baselines, all aliases) =="
kernel_py -m app.services.eval.real \
  --questions ../eval_questions.jsonl \
  --docs ../eval_documents.yaml \
  --baselines full

echo "== 6/6 publish benchmark_latest =="
LATEST="$(ls -t reports/eval_real_*.json 2>/dev/null | head -1)"
if [[ -z "${LATEST}" ]]; then
  echo "ERROR: no eval_real_*.json in reports/"
  exit 1
fi
cp -f "${LATEST}" reports/benchmark_latest.json
cp -f "${LATEST%.json}.md" reports/benchmark_latest.md
echo "Presentation table: reports/benchmark_latest.md"
head -40 reports/benchmark_latest.md
