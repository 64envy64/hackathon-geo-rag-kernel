# Kernel — open-weight, on-prem Document-AI for subsurface geology

> **Демо:** пошаговые сценарии ТЗ (factoid+citation / multi-hop graph / OCR-таблица /
> honest refusal) с командами — в [`DEMO.md`](DEMO.md).

> Every answer is cited to the exact local page region, and it runs air-gapped on data
> that legally cannot touch OpenAI / Anthropic / Gemini. **No citation = no answer.**

Full plan: [`../GEO_RAG_PLAN_V2.md`](../GEO_RAG_PLAN_V2.md). Current state: contracts + ModelGateway
(policy/preflight/audit) + Redis/Dramatiq JobQueue + a **real** multi-format
ingest→OCR(routes)→ParsedDocument→chunk→Qdrant hybrid-index→FACTS→rerank→cited-answer→bbox-viewer
spine. OCR routing is multi-primary: `tesseract-rus` for text, `tesseract-table` for
table/formula structure, `gemma3-vlm` for figure descriptions. GraphRAG includes source-grounded
entity/relation extraction, optional LLM structured extraction, Neo4j drop-in, evidence-backed
community summaries, and query planning over vector/BM25/facts/graph/table/figure substrates.
Full React demo UI exists; remaining work is running final benchmark numbers on the target laptop.

**Evidence viewer (hero):** open **`/viewer`** (zero-build vanilla, no npm) — ask a question, get a
cited answer with a grounding badge, click a citation chip → the rendered page opens with the exact
**bbox region highlighted**. A production React component (`frontend/react/`, `PageBboxViewer`) builds
to `/app` via `npm run build`. Citations are always LOCAL (page image + bbox), never the model output.

## Run the skeleton (no GPU, no keys, no network)

```bash
cp .env.example .env                       # defaults: INFERENCE_MODE=remote, NO_NETWORK=true
python -m venv .venv && source .venv/bin/activate
pip install -e .                           # base deps only (light)
bash scripts/fetch_samples.sh              # open-access REPORT sample (not committed)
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
`reports/ocr_bakeoff_<ts>.{json,md}`. Latest local report:
`reports/ocr_bakeoff_20260609T213511Z.md` selected:

- `text_ocr`: `tesseract-rus`, mean CER `0.3083` over 7 gold pages.
- `table_formula`: `tesseract-table`, table/formula preservation `0.67`.
- `figure_vlm`: `gemma3-vlm`, real local Ollama VLM, but slow on CPU/M1 (`~80s/page` in the report).

Docling/TableFormer artifacts are cached, but the heavy CPU bake-off is opt-in via
`DOCLING_BAKEOFF=1`; default bake-off stays reproducible. Manual gold protocol:
`data/eval/ocr_gold/README.md`.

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
retrieval recall, citation accuracy, correct abstention, graph routing, faithfulness proxy,
answer relevance, entity precision/recall, and latency are deterministic; answer/numeric quality
needs a real LLM gateway. Each rung is a `RetrievalConfig` ablation (`retrieval_mode`,
`use_rerank`, `use_facts`, `use_graph`); `index.search(mode=…)` does dense/sparse/hybrid.
Writes `reports/eval_<ts>.{json,md}`.

Real prepared eval set:

```bash
bash scripts/fetch_samples.sh
bash scripts/eval.sh --questions ../eval_questions.jsonl --docs ../eval_documents.yaml \
  --only REPORT
```

The runner ingests referenced aliases, skips questions whose docs are not ingested, and writes
`reports/eval_real_<ts>.{json,md}`. The command above runs the full baseline ladder; use
`--max-pages 1 --limit 1 --baselines full` only for quick smoke.

## Compliance audit
```bash
bash scripts/audit.sh    # ruff + pytest + wheel build + forbidden-package grep over uv.lock & source
```
The `uv.lock` is kept free of forbidden packages (`openai`/`anthropic`/`langchain-openai`/…).
vLLM is an **external container only** (it depends on the `openai` package) and `ragas` is
**excluded** (pulls `langchain-openai`); eval uses custom open-weight metrics instead.

## Honest status
- **Auth**: API-key dependency is wired but **OFF** by default (`REQUIRE_AUTH=false`).
- **Tenant isolation**: `tenant_id` is carried in contracts but **not yet enforced** as a
  store filter. Single-tenant in practice today.
- **Multi-format ingest**: real for PDF/DOCX/images; DJVU is wired through the source layer when
  local conversion tooling is present. DOCX has no page-image preview/bbox by nature, and the job says so.
- **OCR routes**: real multi-primary route map in `data/ocr_routes.yaml`:
  `text_ocr=tesseract-rus`, `table_formula=tesseract-table`, `figure_vlm=gemma3-vlm`.
  Docling/TableFormer is installed/cached but opt-in for CPU bake-off.
- **Chunking + hybrid retrieval + cited answers**: real end-to-end. `/query` answers on real OCR
  text with page+bbox citations; `fast` mode has a deterministic facts-first path for numeric answers.
  A document is marked `indexed` **only when chunks actually landed** — a render-but-no-OCR run is
  `failed` (re-ingestable), never a silent empty "indexed" doc. `figure_caption` chunks (VLM image
  descriptions) are citable for descriptive claims but are **excluded from the numeric gate** — a
  number a VLM invents in a figure description can never legitimize that number in an answer.
  The trace's `query_plan` is **advisory** (`executed:false`): routing today follows `RetrievalConfig`
  + `QueryMode`; the planner's per-route flags are surfaced for audit/UI but not yet wired.
- **Embeddings/rerank**: `auto` can fall back to deterministic stubs offline; the local demo `.env`
  uses strict `bge-m3` and `bge-reranker-v2-m3`. `/readiness/models` must not show stubs for the final run.
- **Index backend**: in-memory by default for tests; the local demo `.env` uses `INDEX_BACKEND=qdrant`.
- **FACTS exact-match**: built — numeric-in-prose + table extraction (generation-versioned, replace-on-reingest), numeric/parameter queries hit FACTS first, and a post-generation numeric gate drops/abstains any answer number not backed by a Fact or cited chunk.
- **Reranker accurate-mode**: built — `accurate` mode reranks at most 20 hybrid candidates via `RERANKER_MODE`; `fast`/`auto` stay RRF-only.
- **bbox-viewer**: built — `/viewer` (vanilla, zero-build) + a React `PageBboxViewer` (`npm run build` → `/app`). Click-citation → page image with the bbox region highlighted. Backend serves `GET /documents/{doc_id}/pages/{n}/image`.
- **GraphRAG**: built — deterministic entity normalization (`скв.247`≡`скважина №247`,
  `Ю₁³`≡`Ю1-3`), entities/relations extracted per generation (replace-on-reingest), and every edge
  carries enforced `source_refs` (no citation = no edge, rejected at upsert). Optional
  `GRAPH_EXTRACTION_MODE=hybrid|llm` adds ModelGateway structured extraction for field/well/
  formation/suite/horizon/parameter/unit/date/study relations, with rule fallback. Query planning
  now exposes vector/BM25/facts/graph/table/figure choices in the trace. Community summaries are
  deterministic and evidence-backed (`GET /graph/communities`,
  `trace.subgraph.community_summaries`): they summarize connected/ego communities from already
  validated edges and include page+bbox quote refs, but they never replace cited edge evidence.
- **Persisted infra**: compose provides Postgres/Redis/Qdrant/Neo4j; the local demo `.env` points
  metadata/jobs to Postgres, queue to Redis/Dramatiq, index to Qdrant, graph to Neo4j. Tests keep
  memory fallbacks. Dedup is **tenant-scoped** (`find_by_sha(sha, tenant_id)`); a duplicate-content
  insert **raises** (the API converts the race into a dedup response) rather than silently dropping
  the row. `failed`/empty docs **re-ingest** under the same `doc_id` instead of being dedup-pinned.
  Graph doc-filtering **fails closed**: if the metadata store is unreachable or has no `indexed`
  docs, graph routing returns nothing (an orphan edge never becomes a citation whose document 404s).
  For a clean demo recording, `bash scripts/reset_corpus.sh --yes` wipes the persisted corpus.
- **eval baseline ladder**: built — `bash scripts/eval.sh --questions ../eval_questions.jsonl
  --docs ../eval_documents.yaml [--only REPORT --baselines full --closed-book]` ingests the
  referenced aliases, resolves them to real `doc_id`s, skips questions whose docs aren't ingested,
  and reports per-baseline metrics. **Honesty split is enforced per-call, not by config**: content
  metrics (`answer_contains`, `numeric_correct`, `answer_relevance`, `faithfulness_proxy`,
  `entity_recall`) are `None` unless the answering call actually hit a live model (a stubbed gateway
  stamps `egress=remote-simulated` and suppresses them — a mislabeled `INFERENCE_MODE` can't fake a
  score). Recall/citation are **doc-aware** (gold doc + page); retrieval is **open-corpus** by
  default (`--closed-book` is an opt-in ablation that narrows to the gold doc). `entity_precision`
  reports `None` (gold-substring precision is tautological).
- **UI**: React app supports document upload, job progress/status, document list, chat, clickable
  citations/bbox preview, graph neighborhood panel, and toasts. Remaining work is visual polish and
  demo script hardening.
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
Backend/data plane is at hackathon MVP level with honest limitations: VLM is functional but slow on
CPU/M1, and final production choice between local Ollama/vLLM and OpenRouter open-weight remains a
deployment decision. The main remaining item before presentation is running the final live benchmark
and UI click-through on the target laptop.
