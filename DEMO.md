# Kernel — демо-сценарии (ТЗ §8.2, сценарии 1–3 + honest refusal)

Профиль по умолчанию — **remote OpenRouter open-weight** (LLM `deepseek/deepseek-v4-flash`,
VLM `qwen/qwen3-vl-30b-a3b-instruct`) + локальный BGE-M3 retrieval. Проприетарные API не
используются ни на одном шаге (см. `bash scripts/audit.sh`).

Подготовка (один раз):

```bash
cd kernel
docker compose --profile remote up -d postgres redis qdrant neo4j   # persisted инфра
cp .env.example .env            # впиши OPENROUTER_API_KEY (ТОЛЬКО здесь; .env в .gitignore)
export PYTHONIOENCODING=utf-8                                        # Windows Git Bash
uv sync --extra ingest --extra stores --extra embed                 # или готовый .venv (uv опционален)
bash scripts/precache_models.sh                                     # BGE-M3 + reranker в кэш
bash scripts/fetch_corpus.sh                                        # учебники A/B → data/corpus/
bash scripts/fetch_samples.sh                                       # open-access REPORT (НГТП 36/2015)
bash scripts/bakeoff.sh                                             # → data/ocr_routes*.yaml (+ отчёт)
bash scripts/reset_corpus.sh --yes                                  # чистый старт
bash scripts/ingest_eval_corpus.sh                                  # полный ingest A+B+REPORT (CPU OCR)
```

> **Windows Tesseract:** `winget install UB-Mannheim.TesseractOCR` ставит только `eng`. Для
> кириллицы положи `rus.traineddata` в `~/.tessdata/` (его подхватит `scripts/_env.sh` через
> `TESSDATA_PREFIX`) — либо просто используй `bash scripts/bakeoff_docker.sh` / контейнерный
> ingest (в образе уже стоит `tesseract-ocr-rus`).

API/UI:

```bash
docker compose --profile remote up -d backend worker     # API на :8000 (одна команда)
# либо хостом: cd backend && uv run uvicorn app.main:app --port 8000
```

UI: **http://localhost:8000/app** (React: upload → job progress → документы → чат →
клик по цитате → страница с подсвеченным bbox → graph-панель). Fallback без npm: `/viewer`.

OCR-маршруты выбирает бейкофф по числам (не вручную), см. `reports/ocr_bakeoff_*.md`:
`text_ocr=tesseract-rus`, `table_formula=tesseract-table`, `figure_vlm=openrouter-vlm`
(open-weight Qwen3-VL через OpenRouter, gated на figure-страницы; в bulk-ingest отключён через
`data/ocr_routes_eval.yaml` для скорости).

---

## Сценарий 1 — фактоидный числовой ответ с локальной цитатой

> «Какая эффективная пористость определена в скважине 601?»

```bash
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"Какая эффективная пористость определена в скважине 601?","mode":"accurate"}'
```

Ожидание: ответ содержит **6,4 %**, citations → REPORT **PDF стр. 10** с bbox
(источник: «В скв. 601 эффективная пористость определена 6,4%…»). Путь: FACTS exact-match
(параметр=пористость, entity=скважина 601) → numeric gate пропускает только числа,
подтверждённые фактом/цитатой. Другие проверенные gold: глубина **2665,65 м** в скв. 153
(стр. 9), пластовая температура баженовской свиты **105 °C** (стр. 15).

## Сценарий 2 — multi-hop через граф (graph-as-router)

> «В каких скважинах, вскрывших баженовскую свиту, проводились исследования керна?»

```bash
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"В каких скважинах, вскрывших баженовскую свиту, проводились исследования керна?","mode":"accurate"}'
```

Ожидание: маршрутизация по графу `баженовская свита → скважина 153 / 601` (рёбра
`CORE_STUDY_PERFORMED`, `trace.subgraph` непуст), evidence-чанки со **стр. 9/10** с bbox —
ответ цитирует чанки-доказательства рёбер, а не «факты из графа» (no citation = no edge).
Read-only graph API: `GET /graph/entities`, `GET /graph/neighborhood/{id}`,
`GET /graph/communities`, `POST /graph/search`.

## Сценарий 3 — скан/таблица через OCR-маршруты

> «Каково содержание метана (CH4) в газе Уренгойского месторождения по таблице состава газа?»

```bash
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"Каково содержание метана (CH4) в газе Уренгойского месторождения по таблице состава газа севера Тюменской области?","mode":"accurate"}'
```

Источник — **сканированный учебник B, Таблица 18, PDF стр. 273** (gold: Уренгойское CH4 = 98,50 %).
Полный 288-страничный скан B индексируется на CPU через `tesseract-rus`+`tesseract-table`
(маршруты из бейкоффа). Реальный табличный OCR на старом скане ограничен — verbatim качество
ячеек см. в `reports/ocr_bakeoff_*.md` (страница `B_p273`, human-gold протокол) и в выводе
сценарного бенчмарка.

## Сценарий 4 (wedge) — honest refusal

> «Какой дебит нефти получен при испытании скважины № 312 на Самотлорском месторождении?»

Данных нет в корпусе → ожидание: **«Недостаточно информации»** (детерминированная абстенция +
numeric gate), а не правдоподобная галлюцинация.

---

## Бенчмарки (числами)

```bash
# 1) 5-ступенчатая лестница (BM25 / dense / hybrid / hybrid+rerank / full) на всех 18 вопросах:
bash scripts/eval.sh --baselines full   # или без --baselines: полная лестница BM25→full

# 2) сценарный бенчмарк (3 сценария ТЗ + refusal), full pipeline vs BM25-baseline, с цитатами:
bash scripts/scenario_benchmark.sh
```

Метрики разделены честно: model-independent (retrieval_recall / citation_accuracy /
abstention_correct / graph_routed / latency) против needs-real-LLM (answer_contains,
numeric_correct, faithfulness, entity_*) — вторые считаются ТОЛЬКО на живой open-weight модели
(под стабом = None, не ложный 0). Отчёты: `reports/eval_real_*.md`, `reports/scenario_benchmark_*.md`.
```
