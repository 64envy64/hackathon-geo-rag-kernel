# Kernel — демо-сценарии (ТЗ §сценарии 1–3)

Подготовка (один раз):

```bash
docker compose --profile remote up -d postgres redis qdrant neo4j   # persisted профиль
ollama pull qwen3:4b gemma3:4b                                      # локальные open-weight LLM/VLM
cd kernel && uv sync --extra ingest --extra stores --extra embed
bash scripts/fetch_samples.sh                                        # open-access REPORT sample
# .env: INFERENCE_MODE=local, NO_NETWORK=false, EMBEDDER_MODE=bge-m3,
#       RERANKER_MODE=bge-reranker-v2-m3, INDEX_BACKEND=qdrant, GRAPH_BACKEND=neo4j
uv run uvicorn app.main:app --port 8000 &          # из backend/
# корпус: открытый отчёт НГТП 36/2015 (Пальяновское, баженовская свита; open access, ISSN 2070-5379)
uv run --extra ingest python -m app.services.ingest.cli data/samples/ngtp_36_2015_palyanovskoye_bazhenov.pdf
```

UI: **http://localhost:8000/app** (React: upload → job progress → документы → чат →
клик по цитате → страница с подсвеченным bbox → graph-панель). Fallback: `/viewer`.

**Чистый корпус перед записью** (если в сторах остались тестовые документы — видно по
лишним цитатам типа «Скважина 777»): `bash scripts/reset_corpus.sh --yes`, затем один
чистый ingest REPORT. Для быстрого/детерминированного прогона используйте eval-профиль
без медленного image-captioning:

```bash
OCR_ROUTES_PATH=data/ocr_routes_eval.yaml \
  uv run --extra ingest --extra stores --extra embed \
  python -m app.services.ingest.cli data/samples/ngtp_36_2015_palyanovskoye_bazhenov.pdf
```

Full route-map остаётся в `data/ocr_routes.yaml`: `figure_vlm=gemma3-vlm`
(≈80 c/figure-стр. на CPU) и подтверждается bakeoff-отчётом.

---

## Сценарий 1 — фактоидный числовой ответ с локальной цитатой

> «Какая эффективная пористость определена в скважине 601?»

```bash
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"Какая эффективная пористость определена в скважине 601?","mode":"accurate"}'
```

Ожидание: ответ содержит **6,4 %**, citations → REPORT **PDF стр. 10** с bbox
(источник: «В скв. 601 эффективная пористость определена 6,4%…» — сверено с born-digital
текстом публикации). Путь: FACTS exact-match (параметр=пористость, entity=скважина 601) →
numeric gate пропускает только числа, подтверждённые фактом/цитатой.
Аналогичные проверенные gold-вопросы: глубина **2665,65 м** в скв. 153 (стр. 9),
пластовая температура баженовской свиты **105 °C** (стр. 15).

## Сценарий 2 — multi-hop через граф (graph-as-router)

> «В каких скважинах, вскрывших баженовскую свиту, проводились исследования керна?»

```bash
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"В каких скважинах, вскрывших баженовскую свиту, проводились исследования керна?","mode":"accurate"}'
```

Ожидание: маршрутизация по графу `баженовская свита → скважина 153 / 601`
(`trace.subgraph` непуст: сущности+рёбра), evidence-чанки со **стр. 2/9/10** с bbox —
ответ цитирует чанки-доказательства рёбер, а не «факты из графа» (no citation = no edge).
Графовая панель UI показывает соседство сущности и evidence-backed community summaries.
Read-only API: `GET /graph/entities`, `GET /graph/neighborhood/{id}`,
`GET /graph/communities`, `POST /graph/search`.

## Сценарий 3 — скан/таблица через OCR-маршруты

Маршруты выбраны бейкоффом по числам (reports/ocr_bakeoff_*.md), не вручную:
`text_ocr=tesseract-rus` (mean CER 0.31 на 7 gold-страницах: human gold для сканов +
born-digital gold для отчёта), `table_formula=tesseract-table` (структурный сигнал 0.67),
`figure_vlm=gemma3-vlm` (локальная VLM, gated на figure-страницы).

```bash
bash scripts/bakeoff.sh        # воспроизводимый отчёт: gates, CER, latency, выбор маршрутов
```

Демонстрация на отчёте: таблица литотипов (REPORT стр. 5) проходит table-маршрут, числовые
ячейки попадают в FACTS (честно: качество табличного OCR на CPU ограничено — см. отчёт).
Сканированный учебник (Таблица 18, «Уренгойское CH4 = 98,50 %», PDF стр. 273) включён в
bake-off манифест (`B_p273`) с human-gold протоколом; полный ingest 288-страничного скана —
GPU-задача, в CPU-демо не входит (честная граница).

## Сценарий 4 (wedge) — honest refusal

> «Какой дебит нефти получен при испытании скважины № 312 на Самотлорском месторождении?»

Данных нет в корпусе → ожидание: **«Недостаточно информации»** (детерминированная
абстенция + numeric gate), а не правдоподобная галлюцинация.

---

## Eval (доказательства числами)

```bash
bash scripts/eval.sh --questions ../eval_questions.jsonl --docs ../eval_documents.yaml \
  --only REPORT                           # full ladder; --closed-book = ablation-потолок
```

Метрики разделены честно: model-independent (retrieval/citation/abstention/graph_routed/latency)
против needs-real-LLM (answer_contains, numeric_correct, faithfulness, entity_*) — вторые
считаются ТОЛЬКО на живой модели (под стабом = None, не ложный 0).
