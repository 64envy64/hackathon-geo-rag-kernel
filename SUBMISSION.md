# Submission Runbook

Use this on the target laptop to get reproducible demo state and benchmark reports.

## 1. Install + data

```bash
cd kernel
uv sync --extra ingest --extra stores --extra embed
bash scripts/fetch_samples.sh
docker compose --profile remote up -d postgres redis qdrant neo4j
```

## 2. Choose model runtime

Remote OpenRouter open-weight profile:

```bash
export INFERENCE_MODE=remote
export NO_NETWORK=false
export OPENROUTER_API_KEY="..."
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

## 3. Clean corpus + ingest REPORT

```bash
bash scripts/reset_corpus.sh --yes
uv run --extra ingest --extra stores --extra embed \
  python -m app.services.ingest.cli data/samples/ngtp_36_2015_palyanovskoye_bazhenov.pdf
```

Expected clean state after ingest: one indexed REPORT document, Qdrant chunks, Postgres facts,
Neo4j entities/relations, no smoke-test documents.

## 4. Start UI/API

```bash
uv run uvicorn app.main:app --port 8000
```

Open `http://localhost:8000/app`.

## 5. Acceptance checks

```bash
bash scripts/audit.sh
curl -s localhost:8000/readiness/models
bash scripts/bakeoff.sh
bash scripts/eval.sh --questions ../eval_questions.jsonl --docs ../eval_documents.yaml \
  --only REPORT
```

The eval command above runs the full ladder: `bm25`, `dense`, `hybrid`, `hybrid+rerank`, `full`.
Use `--baselines full --limit 1` only for quick smoke, not for the benchmark table.

## 6. Demo queries

```bash
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"Какая эффективная пористость определена в скважине 601?","mode":"accurate"}'

curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"В каких скважинах, вскрывших баженовскую свиту, проводились исследования керна?","mode":"accurate"}'

curl -sX GET localhost:8000/graph/communities
```
