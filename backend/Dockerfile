FROM python:3.12-slim

# tesseract (rus) so the OCR text route works in-container; libgl for pdf/image libs.
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-rus libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN pip install --no-cache-dir uv

# Mirror the repo layout so REPO_ROOT (parents[2] of app/settings.py) == /app and
# data/ + model_policy.yaml + ocr_routes.yaml resolve the same as in dev.
COPY pyproject.toml /app/pyproject.toml
COPY README.md /app/README.md
COPY backend /app/backend
COPY model_policy.yaml /app/model_policy.yaml
COPY data /app/data
# zero-build bbox-viewer (vanilla HTML/JS) — served at /viewer. The React app under
# frontend/react/ is an optional `npm run build` (dist/ mounted at /app when present).
COPY frontend/viewer.html frontend/viewer.js /app/frontend/

# Real ingest + stores deps (fitz, pytesseract, qdrant-client, neo4j, dramatiq, ...).
# (PaddleOCR-VL / MinerU / DeepSeek-OCR are GPU images, not pip deps — Tesseract is the
#  in-container baseline; point ocr_routes.yaml at a vLLM-served engine for GPU.)
# embed: BGE-M3 indexing inside container (jury ingest+eval must share the same vectors)
RUN uv pip install --system --no-cache ".[ingest,stores,embed]"

ENV PYTHONPATH=/app/backend
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8000"]
