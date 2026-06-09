# Kernel — open-weight, on-prem Document-AI for subsurface geology

> Every answer is cited to the exact local page region, and it runs air-gapped on data
> that legally cannot touch OpenAI / Anthropic / Gemini. **No citation = no answer.**

Full plan: [`../GEO_RAG_PLAN_V2.md`](../GEO_RAG_PLAN_V2.md). Current state: contracts + ModelGateway
(policy/preflight/audit) + JobQueue + a **real** ingest→OCR(text route)→ParsedDocument→chunk→hybrid-index→
FACTS→rerank(accurate mode)→cited-answer→**bbox-viewer** spine (Tesseract baseline; GPU engines via
the bake-off) + **graph-lite** (graph-as-router with enforced source_refs) + an **eval baseline
ladder** (BM25→dense→hybrid→+rerank→full, model-independent metrics). Next: a real GPU OCR bake-off
+ an ingested field report. See "Honest status" below for what is real vs not.

**Evidence viewer (hero):** open **`/viewer`** (zero-build vanilla, no npm) — ask a question, get a
cited answer with a grounding badge, click a citation chip → the rendered page opens with the exact
**bbox region highlighted**. A production React component (`frontend/react/`, `PageBboxViewer`) builds
to `/app` via `npm run build`. Citations are always LOCAL (page image + bbox), never the model output.

## Run the skeleton (no GPU, no keys, no network)

```bash
cp .env.example .env                       # defaults: INFERENCE_MODE=remote, NO_NETWORK=true
python -m venv .venv && source .venv/bin/activate
pip install -e .                           # base deps only (light)
cd backend && uvicorn app.main:app --reload
```

```bash
curl localhost:8000/health
curl localhost:8000/health/dependencies     # shows inference_mode, no_network, policy endpoints
# deterministic abstention (no evidence yet -> honest refusal, never a hallucination):
curl -X POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"Какая нефтенасыщенность пласта БС10 в скважине №247?"}'
curl localhost:8000/audit/model-calls       # route receipts (compliance proof)
```

OpenAPI: `localhost:8000/docs`.

## Run with Docker Compose

```bash
docker compose --profile remote up --build   # OpenRouter open-weight; runs on any laptop
docker compose --profile local  up --build   # vLLM zero-egress; needs NVIDIA GPU
```

## Two execution modes
- **`remote`** (demo default): local render/OCR/index/retrieval/FACTS/graph; LLM/VLM via
  OpenRouter open-weight. UI shows **🔴 REMOTE · data leaves environment**.
- **`local`** (enterprise wedge): all inference via vLLM; egress blocked — zero-egress proof.

`INFERENCE_MODE` switches routing; **citations are always local** (page image + bbox + chunk),
never the remote model's output.

## OCR bake-off (reproducible)
```bash
bash scripts/bakeoff.sh                                  # = uv run --extra ingest python -m app.services.ocr_bakeoff.run
```
Needs the `ingest` extra (pymupdf/pillow/pytesseract). Picks engines per ROUTE
(text_ocr / table_formula / figure_vlm) by number, behind hard gates (operational / no-loop /
stable / usable-bbox; table_formula also requires demonstrated structure). Writes
`reports/ocr_bakeoff_<ts>.{json,md}`. Primary = None until human gold exists (no fabricated winner).
Manual gold protocol: `data/eval/ocr_gold/README.md`.

## Pipeline (engine-agnostic)
`EngineResult → ParsedDocument → chunks → hybrid index → local citations`. Upload runs
render → OCR (any available engine; Tesseract baseline here) → ParsedDocument → chunker →
hybrid index; `/query` then answers on real OCR text with a page+bbox citation.

## Query modes
- **`fast` / `auto`**: hybrid dense+sparse RRF only. Lowest latency, no cross-encoder call.
- **`accurate`**: hybrid RRF retrieves up to `RERANK_CANDIDATE_CAP` candidates (hard-capped at 20),
  then reranks them with `RERANKER_MODE` (`bge-reranker-v2-m3` strict, or `auto` with deterministic
  offline fallback). FACTS exact-match still runs first for numeric/parameter questions.

## Eval (baseline ladder)
```bash
bash scripts/eval.sh                                    # = uv run --extra ingest python -m app.services.eval.run
```
Runs the 5-rung ladder (`bm25` / `dense` / `hybrid` / `hybrid+rerank` / `full`) over a question set,
same answerer at every rung so deltas are attributable to retrieval. Metrics split by honesty:
**model-independent** (retrieval recall, citation accuracy, correct abstention, graph routing) are
real offline; **answer_contains / numeric_correct** need a real LLM gateway and report `None` under
the stub. Each rung is a `RetrievalConfig` ablation (`retrieval_mode`, `use_rerank`, `use_facts`,
`use_graph`); `index.search(mode=…)` does dense/sparse/hybrid. Writes `reports/eval_<ts>.{json,md}`.
The offline command seeds a tiny demo corpus; point `run_eval()` at an ingested field report for real
numbers.

## Compliance audit
```bash
bash scripts/audit.sh    # ruff + pytest + wheel build + forbidden-package grep over uv.lock & source
```
The `uv.lock` is kept free of forbidden packages (`openai`/`anthropic`/`langchain-openai`/…).
vLLM is an **external container only** (it depends on the `openai` package) and `ragas` is
**excluded** (pulls `langchain-openai`); eval uses custom open-weight metrics instead.

## Honest status (not yet implemented — don't oversell)
- **Auth**: API-key dependency is wired but **OFF** by default (`REQUIRE_AUTH=false`).
- **Tenant isolation**: `tenant_id` is carried in contracts but **not yet enforced** as a
  store filter. Single-tenant in practice today.
- **OCR (text route)**: real — Tesseract baseline runs on render output (the GPU engines plug in via the bake-off + `data/ocr_routes.yaml`). `table_formula`/`figure_vlm` routes are off until a real bake-off picks them.
- **Chunking + hybrid retrieval + cited answers**: real end-to-end (in-memory hybrid index, dense+sparse RRF). `/query` answers on real OCR text with a page+bbox citation.
- **Embeddings**: `EMBEDDER_MODE=auto` falls back to a deterministic stub offline; set `bge-m3` for the real model (strict, fail-closed). `/readiness/models` shows the resolved active `embedding_model_id`.
- **Index backend**: in-memory by default; `INDEX_BACKEND=qdrant` wires the Qdrant hybrid drop-in.
- **FACTS exact-match**: built — numeric-in-prose + table extraction (generation-versioned, replace-on-reingest), numeric/parameter queries hit FACTS first, and a post-generation numeric gate drops/abstains any answer number not backed by a Fact or cited chunk.
- **Reranker accurate-mode**: built — `accurate` mode reranks at most 20 hybrid candidates via `RERANKER_MODE`; `fast`/`auto` stay RRF-only.
- **bbox-viewer**: built — `/viewer` (vanilla, zero-build) + a React `PageBboxViewer` (`npm run build` → `/app`). Click-citation → page image with the bbox region highlighted. Backend serves `GET /documents/{doc_id}/pages/{n}/image`.
- **graph-lite (GraphRAG)**: built — deterministic entity normalization (`скв.247`≡`скважина №247`, `Ю₁³`≡`Ю1-3`), entities/relations extracted per generation (replace-on-reingest), **every edge carries enforced `source_refs`** (no citation = no edge, rejected at upsert). The graph is a **router**: multi-hop traversal returns the edges' evidence chunks (page+bbox), never graph facts; an entity with no traversable edge yields nothing. Read-only API `GET /graph/{entities,entities/{id},neighborhood/{id}}` + `POST /graph/search`; the answer trace carries the routing subgraph. In-memory ref + Neo4j drop-in (`GRAPH_BACKEND=neo4j`). No community summaries.
- **eval baseline ladder**: built — `bash scripts/eval.sh` runs `bm25 / dense / hybrid / hybrid+rerank / full` over a question set with one answerer, isolating retrieval deltas. `RetrievalConfig` ablates `{retrieval_mode, use_rerank, use_facts, use_graph}`; `index.search(mode=…)` provides dense/sparse/hybrid. Metrics are split honestly: retrieval recall / citation accuracy / correct abstention / graph routing are **model-independent** (real offline); `answer_contains` / `numeric_correct` need a real LLM and are `None` under the stub. Offline run seeds a demo corpus and writes `reports/eval_<ts>.{json,md}`. Next: **real GPU OCR bake-off + ingested field report**.
- **/health**: lightweight — `/health/dependencies` reports modes + real TCP probes and does NOT lazy-load models; `/readiness/models` resolves the active embedder/reranker model ids (may lazy-load BGE / fall back to stub).

## ModelGateway (capability layer)
`preflight` → `provider-policy-as-code` ([`model_policy.yaml`](model_policy.yaml)) → `route-receipt`.
Routing key is `{model_id, provider, modalities, structured_outputs, zdr, egress}` — not the
model_id alone. **Fail-closed**: if no endpoint satisfies the request (e.g. ZDR required but
none available), the call raises rather than silently routing elsewhere. Forbidden providers
(OpenAI incl. gpt-oss, Anthropic, Gemini, Mistral-proprietary, Cohere) are rejected even if
mistakenly added to the table. No `openai` package — httpx over the OpenAI-compatible REST.

## Tests
```bash
pip install -e ".[dev]"
pytest          # offline; verifies stub run, fail-closed routing, forbidden bans, abstention
```

## Status
Skeleton runs one-command offline. Eval baseline ladder is wired (`scripts/eval.sh`, model-independent
metrics real offline). Next: real GPU OCR bake-off numbers for route selection → ingest one open field
report → run the ladder on it with a live LLM → slide deck.
