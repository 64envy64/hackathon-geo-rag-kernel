# Kernel — интеллектуальная система анализа геологической документации

**Document-AI + RAG/GraphRAG для геологических отчётов, книг и сканов, полностью на моделях
с открытыми весами.** Парсит PDF/DOCX/DJVU/сканы с сохранением структуры (таблицы, формулы,
подписи к рисункам), строит векторный и графовый индексы и отвечает на вопросы геологов
**с обязательной цитатой на конкретную страницу и регион (bbox)**. Аналог LlamaParse,
специализированный под нефтегазовую геологию и работающий on-prem.

> **Нет цитаты — нет ответа.** Каждое число в ответе подтверждается фактом из источника или
> процитированным фрагментом; иначе система честно отвечает «Недостаточно информации».
> Проприетарные API (OpenAI / Anthropic / Google / Mistral / Cohere) запрещены **на каждом шаге**
> и блокируются policy-as-code — проверка: `bash scripts/audit.sh`.

---

## 1. Запуск одной командой

```bash
cp .env.example .env            # впиши OPENROUTER_API_KEY (ключ живёт ТОЛЬКО здесь; .env в .gitignore)
docker compose --profile remote up --build      # postgres + redis + qdrant + neo4j + API + worker
```

API на **http://localhost:8000** — `/health`, OpenAPI `/docs`, UI `/app`, zero-build viewer `/viewer`.
Профиль `remote` — LLM/VLM через OpenRouter open-weight, эмбеддинги BGE-M3 локально. Для zero-egress
(vLLM/Ollama на своём GPU) — `--profile local`. Скелет стартует и **без ключей/сети**
(`NO_NETWORK=true` в `.env.example`): policy/preflight/абстенция работают на StubProvider.

### Полный демо-прогон (учебники A/B + открытый отчёт)

```bash
bash scripts/precache_models.sh        # BGE-M3 + reranker в кэш (1 раз, нужна сеть)
bash scripts/fetch_corpus.sh           # учебники A/B → data/corpus/ (см. §8 «Корпус»)
bash scripts/fetch_samples.sh          # открытый отчёт НГТП 36/2015
bash scripts/bakeoff.sh                # выбор OCR-маршрутов по числам → data/ocr_routes*.yaml
bash scripts/reset_corpus.sh --yes     # чистый стор
bash scripts/ingest_eval_corpus.sh     # полный ingest A+B+REPORT
```

Скрипты работают **с `uv` и без него** (фолбэк на проектный `.venv`, см. `scripts/_py.sh`).
Windows — через **Git Bash**; подробный runbook в [`SUBMISSION.md`](SUBMISSION.md),
демо-сценарии в [`DEMO.md`](DEMO.md).

---

## 2. Модели (только открытые веса)

| Роль | Модель | Доступ |
|------|--------|--------|
| LLM (ответ, NER/RE, judge) | `deepseek/deepseek-v4-flash` | OpenRouter |
| VLM (описания рисунков, OCR-коррекция) | `qwen/qwen3-vl-30b-a3b-instruct` | OpenRouter |
| Эмбеддинги (dense+sparse) | `BAAI/bge-m3` | локально |
| Reranker (cross-encoder) | `BAAI/bge-reranker-v2-m3` | локально |
| OCR (текст / таблицы) | `tesseract-rus` / `tesseract-table` | локально |

`ModelGateway` — **provider-policy-as-code** ([`model_policy.yaml`](model_policy.yaml)): ключ маршрута —
кортеж `{model_id, provider, modalities, structured_outputs, zdr, egress}`. Запрещённые провайдеры
отклоняются, даже если их добавить в таблицу. Каждый вызов оставляет **route-receipt** в аудите
(`GET /audit/model-calls`). Альтернативы по ТЗ: DeepSeek-OCR-2 / Qwen2.5-VL (требуют GPU), Ollama/vLLM.

---

## 3. Три демо-сценария (ТЗ §8.2)

```bash
# 1) Фактоид с одним источником: число + единица + локальная цитата
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"Какая эффективная пористость определена в скважине 601?","mode":"accurate"}'
# → 6,4 %, цитата REPORT стр.10 (bbox); путь FACTS exact-match + numeric gate

# 2) Multi-hop через граф: Месторождение → Скважины → Свита → Исследования
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"В каких скважинах, вскрывших баженовскую свиту, проводились исследования керна?","mode":"accurate"}'

# 3) Сканированная таблица: OCR + понимание табличной структуры
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"Каково содержание метана (CH4) в газе Уренгойского месторождения по таблице состава газа севера Тюменской области?","mode":"accurate"}'

# 4) Honest refusal: данных нет → «Недостаточно информации» (не галлюцинация)
curl -sX POST localhost:8000/query -H 'Content-Type: application/json' \
  -d '{"question":"Какой дебит нефти получен при испытании скважины № 312 на Самотлорском месторождении?"}'
```

UI `/app`: загрузка → прогресс пайплайна → чат → клик по цитате → страница с подсвеченным **bbox** →
панель графа знаний.

---

## 4. Архитектура

**Пайплайн документа** (`backend/app/services/`):
```
файл → формат → render → OCR-маршруты(text/table/figure-VLM) → ParsedDocument
     → семантические чанки → FACTS(числа+bbox) + граф(сущности/рёбра с source_refs)
     → гибридный индекс (Qdrant dense+sparse) + BM25 + Neo4j-граф
```
**Ответ на запрос**:
```
вопрос → retrieval (RAG: vector+BM25+RRF, опц. cross-encoder rerank | GraphRAG: multi-hop по графу)
       → answerer (open-weight LLM, JSON claims→citations)
       → numeric gate (число без подтверждения отбрасывается) → ответ с цитатами [doc:page]+bbox
```
Хранилища: **PostgreSQL** (метаданные/факты/аудит) + **Qdrant** (вектора) + **Neo4j** (граф).
Инкрементальное обновление индексов — versioning по `generation_id` (replace-on-reingest).
Цитаты **всегда локальные** (изображение страницы + bbox), не вывод модели.

---

## 5. Соответствие ТЗ (§6–7)

| Модуль ТЗ | Статус |
|-----------|--------|
| 6.1 Parser (PDF/DOCX/DJVU/скан, текст-слой + OCR-fallback, таблицы/формулы/подписи, идемпотентность) | ✅ |
| 6.2 Vision (VLM-описания рисунков → чанки `figure_caption`) | ✅ open-weight Qwen3-VL через gateway |
| 6.3 NER+RE (геоонтология, нормализация синонимов, привязка к источнику, инкрем. граф) | ✅ rule + опц. LLM structured |
| 6.4 Indexer (вектор BGE-M3, BM25, граф, фильтр метаданных, инкрементальность) | ✅ |
| 6.5 Retriever (RAG / GraphRAG / роутинг) | ✅ RAG+GraphRAG; агентный планировщик — advisory |
| 6.6 Answerer (open-weight LLM, цитаты `[doc:page]`, честный отказ, пост-валидатор) | ✅ numeric gate |
| 6.7 Метрики + baseline (precision/recall, citation accuracy, faithfulness-judge, latency) | ✅ лестница + сценарный бенчмарк |
| 6.8 Демо-интерфейс (загрузка, чат, цитаты, превью страницы, граф) | ✅ React + zero-build viewer |
| 7.1 Backend (REST JSON, Postgres + вектор-БД + граф-БД, docker-compose одной командой) | ✅ |
| 7.2 Модели (только open-weight, OpenRouter/локально; запрет проприетарных API) | ✅ policy + audit |

**Честные ограничения:** агентный планировщик пока advisory (`query_plan.executed=false`);
tenant-isolation в контрактах, но не форсится фильтром стора; DeepSeek-OCR-2 требует CUDA — на CPU
используются Tesseract (текст/таблицы) + Qwen3-VL (рисунки), что задокументировано в bake-off отчёте.

---

## 6. Бенчмарки

```bash
bash scripts/eval.sh                    # 5-ступенчатая лестница BM25→full на 18 вопросах (baseline-сравнение)
bash scripts/eval.sh --baselines full   # только full-пайплайн (быстрый smoke)
bash scripts/scenario_benchmark.sh      # 3 сценария ТЗ + refusal, full vs BM25, с цитатами
```

**Полный пайплайн на эталонном наборе (18 вопросов, live open-weight LLM):**

| retrieval_recall | citation_accuracy | abstention_correct | graph_routed | faithfulness | answer_relevance | answer_contains | numeric_correct |
|---|---|---|---|---|---|---|---|
| 0.625 | 0.667 | 0.944 | **1.0** | **1.0** | 0.933 | 0.867 | **1.0** |

Метрики честно разделены: **model-independent** (retrieval/citation/abstention/graph_routed/latency)
считаются всегда; **needs-real-LLM** (answer_contains, numeric_correct, faithfulness, entity_recall) —
только на живой open-weight модели (под стабом = `None`, не ложный 0). Латентность на CPU высокая
(cross-encoder rerank + live LLM); на GPU/vLLM кратно ниже. Отчёты: `reports/eval_real_*.md`,
`reports/scenario_benchmark_*.md`, OCR bake-off (CER + hard-gates) — `reports/ocr_bakeoff_*.md`.

---

## 7. Структура

```
backend/app/      FastAPI: services/{ingest,parsing,ocr_bakeoff,indexing,retrieval,answer,
                  facts,graph,gateway,eval}, api/, schemas/, stores/ ; tests/
frontend/react/   React-демо (+ zero-build viewer.html)
scripts/          воспроизводимые шаги (bakeoff, ingest, eval, scenario_benchmark, audit, ...)
model_policy.yaml provider-policy-as-code (open-weight allowlist + запреты)
data/             ocr_routes*.yaml, eval/ocr_pages.yaml, eval/ocr_gold/ (human gold)
eval_questions.jsonl / eval_documents.yaml   эталонный набор + маппинг алиасов A/B/REPORT → doc_id
compose.yaml  Dockerfile  README.md  SUBMISSION.md  DEMO.md
```

## 8. Корпус

Учебники A/B (geokniga, открытый доступ) **не редистрибутируются** — положите оба PDF в `data/corpus/`
(или в родительскую папку) и запустите `bash scripts/fetch_corpus.sh`. Открытый отчёт НГТП 36/2015
(DOAJ, ISSN 2070-5379) — `bash scripts/fetch_samples.sh`.

## 9. Тесты и комплаенс-аудит

```bash
bash scripts/audit.sh        # ruff + pytest + сборка колеса + grep запрещённых пакетов/импортов
```
`uv.lock` и исходники свободны от `openai`/`anthropic`/`langchain-openai`/…; vLLM — только внешний
контейнер; `ragas` исключён (тянет langchain-openai) — eval на собственных open-weight метриках.
