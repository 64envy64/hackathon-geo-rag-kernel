# Submission Runbook

Reproducible demo + jury eval on the **target laptop** (Windows Git Bash or macOS/Linux).

> **Windows:** use **Git Bash** (not WSL bash for Docker Desktop volume paths). Set
> `export PYTHONIOENCODING=utf-8` (included in `scripts/_env.sh`). React build:
> `npm.cmd run build` from `frontend/react/`. Never commit API keys — only `kernel/.env`.

## 0. Prerequisites

| Tool | Notes |
|------|--------|
| Docker Desktop | `docker compose --profile remote up -d postgres redis qdrant neo4j` |
| uv | `pip install uv` or installer from astral.sh. **Optional** — `scripts/*.sh` fall back to the project `.venv` when `uv` is absent (`scripts/_py.sh`). |
| Git Bash | Windows shell for `bash scripts/*.sh` |
| Tesseract (host OCR) | `winget install UB-Mannheim.TesseractOCR` (ships **eng only**). For Cyrillic: drop `rus.traineddata` into `~/.tessdata/` (auto-detected by `scripts/_env.sh` via `TESSDATA_PREFIX`), or skip host Tesseract and use `scripts/bakeoff_docker.sh` / container ingest (image has `tesseract-ocr-rus`). |
| Node 20+ (UI) | `cd frontend/react && npm.cmd install && npm.cmd run build` |

Place textbook PDFs (not in git) at **`hackathon/`** root or run `fetch_corpus.sh` after copying:

- `geokniga-geologiya-i-geohimiya-nefti-i-gaza.img.pdf` (A, 173 pp)
- `geokniga-geologiya-i-geohimiya-nefti-i-gaza_6.img.pdf` (B, 288 pp)

## 1. Install + data

```bash
cd kernel
export PYTHONIOENCODING=utf-8
uv sync --extra ingest --extra stores --extra embed
bash scripts/fetch_samples.sh          # REPORT (open access)
bash scripts/fetch_corpus.sh           # A/B → data/corpus/
docker compose --profile remote up -d postgres redis qdrant neo4j
```

## 2. Model runtime + secrets

Copy env (keys stay local):

```bash
cp .env.example .env
# Edit .env ONLY on this machine — do NOT commit OPENROUTER_API_KEY
```

Remote OpenRouter open-weight profile:

```bash
export INFERENCE_MODE=remote
export NO_NETWORK=false
export OPENROUTER_API_KEY="..."    # or set in .env
export OPENROUTER_TIMEOUT_S=300
```

Local zero-egress profile:

```bash
export INFERENCE_MODE=local
export NO_NETWORK=false
export OLLAMA_BASE_URL=http://localhost:11434/v1
ollama pull qwen3:4b gemma3:4b
```

Shared real retrieval/storage profile:

```bash
export POSTGRES_DSN=postgresql+psycopg://kernel:kernel@localhost:5432/kernel
export REDIS_URL=redis://localhost:6379/0
export QDRANT_URL=http://localhost:6333
export NEO4J_URI=bolt://localhost:7687
export NEO4J_AUTH=neo4j/kernelpass
export EMBEDDER_MODE=bge-m3
export RERANKER_MODE=bge-reranker-v2-m3
export INDEX_BACKEND=qdrant
export GRAPH_BACKEND=neo4j
export OCR_ROUTES_PATH=data/ocr_routes_eval.yaml
```

Pre-cache BGE weights (once, needs network):

```bash
bash scripts/precache_models.sh
```

## 3. OCR bake-off → route map

```bash
bash scripts/bakeoff.sh
# Windows without host Tesseract → auto-delegates to:
# bash scripts/bakeoff_docker.sh
```

Writes `reports/ocr_bakeoff_<ts>.{json,md}` and syncs **`data/ocr_routes.yaml`** +
**`data/ocr_routes_eval.yaml`**. Ingest refuses silently empty OCR if routes are all `null`.

## 4. Full eval corpus ingest

```bash
bash scripts/reset_corpus.sh --yes
bash scripts/ingest_eval_corpus.sh
```

Uses `ocr_routes_eval.yaml` (text + table; no slow figure_vlm). Full A+B OCR on CPU may take **hours** — start early or pre-run overnight.

For hero demo with figure captions, re-ingest REPORT with:

```bash
export OCR_ROUTES_PATH=data/ocr_routes.yaml
uv run --extra ingest --extra stores --extra embed \
  python -m app.services.ingest.cli data/samples/ngtp_36_2015_palyanovskoye_bazhenov.pdf
```

## 5. Start UI/API

```bash
cd backend
uv run uvicorn app.main:app --port 8000
```

Open `http://localhost:8000/app` (build React first: `cd frontend/react && npm.cmd run build`).

## 6. Acceptance checks (jury)

```bash
bash scripts/audit.sh
curl -s localhost:8000/readiness/models
bash scripts/bakeoff.sh

# Full eval — all aliases A+B+REPORT (no --only REPORT)
bash scripts/eval.sh --baselines full      # add nothing to run the full BM25→full ladder

# Scenario benchmark — TZ §8.2 scenarios (factoid / multi-hop graph / scanned table) +
# honest refusal, FULL pipeline vs BM25 baseline, with cited answers:
bash scripts/scenario_benchmark.sh
```

Reports: `reports/eval_real_<ts>.{json,md}` — 5-rung ladder, skipped questions listed honestly;
`reports/scenario_benchmark_<ts>.{json,md}` — per-scenario full-vs-baseline with citations.

Quick smoke only: `--baselines full --limit 1` (not for the benchmark table).

One-command full acceptance (tests → bake-off → ingest A+B+REPORT → ladder → publish):
`bash scripts/jury_benchmark.sh` (caps via `RENDER_MAX_PAGES_A/B`; `0` = full corpus).

## 7. Demo queries

```bash
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"Какая эффективная пористость определена в скважине 601?","mode":"accurate"}'

curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"В каких скважинах, вскрывших баженовскую свиту, проводились исследования керна?","mode":"accurate"}'

curl -sX GET localhost:8000/graph/communities
```

## Windows cheat sheet

```bash
# Tesseract on PATH (optional)
export TESSERACT_CMD="/c/Program Files/Tesseract-OCR/tesseract.exe"

# Git Bash + Docker bake-off
bash scripts/bakeoff_docker.sh

# UTF-8 console / pytest
export PYTHONIOENCODING=utf-8
export PYTHONUTF8=1
```
