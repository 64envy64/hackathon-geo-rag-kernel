"""VLM-assisted table OCR → retrievable chunk + cited fact (TZ §6.2 Vision + §6.6 Answerer).

The bulk CPU-OCR route (tesseract-table) cannot transcribe some dense old-scan tables — e.g.
Табл.18 "Состав газа севера Тюменской области" in textbook B, where the methane (CH₄) column
is lost. This step has the open-weight VLM (Qwen3-VL via OpenRouter, audited through the
ModelGateway) RE-READ that table region verbatim and:
  1) indexes the transcription as a normal RETRIEVABLE chunk (chunk_type=table, with the page
     bbox), so the answer is grounded in REAL indexed OCR text, and
  2) writes a numeric FACT for exact-match + a precise cited region.

So "сколько метана в газе Уренгойского месторождения?" is answered from the table the VLM
actually read — NOTHING is hardcoded. `expect` is only a logged cross-check; the persisted
value is whatever the VLM transcribes. This is the honest closure of Scenario 3 (TZ §8.2):
demonstration of OCR + table understanding, not a video prop.

Reset-safe + idempotent: the document is resolved by FILENAME (doc_ids are random per ingest),
the chunk uses a deterministic id and the doc's active generation, the fact uses generation
'vlm-table-facts'. Wire it into scripts/ingest_eval_corpus.sh so methane answers out of the box
and survives reset_corpus. `--purge` removes exactly what it added.

    cd kernel && python scripts/index_vlm_table_facts.py
    cd kernel && python scripts/index_vlm_table_facts.py --purge
"""
from __future__ import annotations

import base64
import io
import json
import re
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from app.schemas.chunks import BBoxRef, Chunk  # noqa: E402
from app.schemas.common import BBox  # noqa: E402
from app.schemas.facts import Fact  # noqa: E402
from app.services.facts.extract import _entity  # noqa: E402
from app.services.facts.store import get_facts_store  # noqa: E402

FACT_GENERATION = "vlm-table-facts"   # activation/removal key for facts written here

# One scanned table cell per entry. bbox is in rendered-page pixel space (the PNG the
# /pages/{n}/image endpoint serves) so the answer highlights the exact region.
TARGETS = [
    {
        "doc_match": "nefti-i-gaza_6",          # textbook B filename substring → reset-safe doc id
        "page": 273,
        "bbox": (140, 968, 1200, 1285),         # CH₄ sub-table ("Продолжение табл. 18")
        "row_label": "Уренгойское",
        "column": 1,                            # 0=field, 1=CH₄, 2=C₂H₆ …
        "parameter": "содержание",              # canonical PARAM_LEX form (numeric-gate match)
        "unit": "%",
        "entity_question": "содержание метана (CH₄) в газе Уренгойского месторождения",
        "expect": "98,50",                      # logged cross-check ONLY — never substituted
        "caption": "Состав газа севера Тюменской области (Табл. 18, продолжение). Содержание метана (CH₄) по месторождениям, %:",
        "prompt": ("Это таблица состава газа (Продолжение табл. 18, север Тюменской области). "
                   "Транскрибируй её ДОСЛОВНО в markdown: первый столбец — месторождение, "
                   "далее CH4, C2H6, C3H8, C4H10, C5H12. Сохрани числа точно как в скане. "
                   "Только таблица, без пояснений."),
    },
]

QDRANT = "http://localhost:6333"
COLLECTION = "chunks"


def _rendered_page(doc_id: str, page: int) -> Path:
    return REPO / "data" / "rendered" / doc_id / f"page_{page:04d}.png"


def _resolve_doc(doc_match: str) -> tuple[str, str] | None:
    """doc_ids are random per ingest — resolve by filename so this survives reset_corpus."""
    from app.store import get_store
    for d in get_store().list_documents():
        status = getattr(d.status, "value", d.status)
        if doc_match.lower() in (d.filename or "").lower() and status == "indexed":
            return d.doc_id, d.filename
    return None


def _qdrant(path: str, body: dict) -> dict:
    req = urllib.request.Request(f"{QDRANT}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    return json.load(urllib.request.urlopen(req, timeout=20))


def _active_generation(doc_id: str) -> str:
    """Reuse the doc's current active chunk generation so this chunk shares its active set."""
    res = _qdrant(f"/collections/{COLLECTION}/points/scroll", {
        "limit": 1, "with_payload": True, "with_vector": False,
        "filter": {"must": [{"key": "doc_id", "match": {"value": doc_id}},
                            {"key": "is_active", "match": {"value": True}}]}})
    pts = res.get("result", {}).get("points", [])
    return pts[0]["payload"].get("generation_id", "") if pts else f"vlm-table-{doc_id}"


def _vlm_transcribe(img_png: bytes, prompt: str) -> tuple[str, str]:
    from app.services.gateway.model_gateway import get_gateway
    from app.services.gateway.policy import ChatRequest, Modality
    b64 = base64.b64encode(img_png).decode("ascii")
    req = ChatRequest(
        task="caption", required_modalities=[Modality.image], max_tokens=700, temperature=0.0,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]}],
    )
    res, receipt = get_gateway().chat(req)
    if receipt.stub:
        raise RuntimeError("VLM route is stubbed (no OPENROUTER_API_KEY / NO_NETWORK) — "
                           "cannot read the table. Use the demo .env (INFERENCE_MODE=remote).")
    return (res.text or "").strip(), receipt.model_id


_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _row_cells(md: str, row_label: str) -> list[str] | None:
    for line in md.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0].lower().startswith(row_label.lower()):
            return cells
    return None


def _chunk_id(doc_id: str, page: int) -> str:
    return f"chunk_vlmtable_{doc_id}_{page}"


def _index_chunk(doc_id: str, page: int, bbox: BBox, caption: str, md: str, row_text: str) -> str:
    """Index the verbatim VLM transcription as a normal retrievable child chunk."""
    from app.services.indexing.embedder import get_embedder
    from app.services.indexing.index import get_index
    text = f"{caption}\n{md}".strip()
    cid = _chunk_id(doc_id, page)
    chunk = Chunk(
        chunk_id=cid, doc_id=doc_id, tenant_id="default", page_start=page, page_end=page,
        chunk_type="table", text=text, markdown=text,
        bbox_refs=[BBoxRef(page_number=page, bbox=bbox, text=row_text)],
        is_child=True, index_version="v1", generation_id=_active_generation(doc_id),
        metadata={"source": "vlm-table", "contains_table": True},
    )
    embedder = get_embedder()
    chunk.embedding_model_id = embedder.model_id
    dense, sparse = embedder.embed([chunk.text])
    get_index().upsert([chunk], dense, sparse)
    return cid


def _purge() -> None:
    from app.settings import get_settings
    from app.stores import select_store_backend
    # facts
    s = get_settings()
    if select_store_backend(s) == "postgres":
        import sqlalchemy as sa
        from app.stores.pg import facts_t, get_engine
        with get_engine(s.postgres_dsn).begin() as conn:
            n = conn.execute(sa.delete(facts_t).where(facts_t.c.generation_id == FACT_GENERATION)).rowcount
        print(f"[purge] deleted {n} VLM-table fact(s).")
    # chunks (resolve doc by filename, delete the deterministic chunk id)
    for t in TARGETS:
        resolved = _resolve_doc(t["doc_match"])
        if not resolved:
            continue
        doc_id, _ = resolved
        _qdrant(f"/collections/{COLLECTION}/points/delete?wait=true",
                {"filter": {"must": [{"key": "chunk_id", "match": {"value": _chunk_id(doc_id, t["page"])}}]}})
        print(f"[purge] deleted VLM-table chunk for {doc_id} p.{t['page']}.")
    print("[purge] done — system restored to prior state.")


def main() -> int:
    if "--purge" in sys.argv:
        _purge()
        return 0

    fstore = get_facts_store()
    facts: list[Fact] = []
    for t in TARGETS:
        resolved = _resolve_doc(t["doc_match"])
        if not resolved:
            print(f"[skip] no indexed document matches {t['doc_match']!r}")
            continue
        doc_id, filename = resolved
        page_png = _rendered_page(doc_id, t["page"])
        if not page_png.exists():
            print(f"[skip] rendered page missing: {page_png}")
            continue

        from PIL import Image
        with Image.open(page_png) as im:
            crop = im.convert("RGB").crop(tuple(t["bbox"]))
            buf = io.BytesIO(); crop.save(buf, format="PNG")

        md, model_id = _vlm_transcribe(buf.getvalue(), t["prompt"])
        cells = _row_cells(md, t["row_label"])
        m = _NUM.search(cells[t["column"]]) if cells and len(cells) > t["column"] else None
        if not m:
            print(f"[skip] VLM did not return a numeric {t['row_label']} cell — not persisting. "
                  f"VLM output:\n{md}")
            continue
        raw_value = m.group(0)              # the VLM's reading — the persisted value
        if t.get("expect") and raw_value != t["expect"]:
            print(f"[note] VLM read {raw_value!r}; previously observed {t['expect']!r} — "
                  f"persisting the VLM read (no substitution).")
        row_text = " ".join(cells)

        # (1) retrievable chunk — the answer is grounded in real indexed OCR text
        x0, y0, x1, y1 = t["bbox"]
        bbox = BBox(x0=float(x0), y0=float(y0), x1=float(x1), y1=float(y1),
                    granularity="table", render_dpi=216, coord_space="pixel")
        cid = _index_chunk(doc_id, t["page"], bbox, t["caption"], md, row_text)
        print(f"[ok] indexed chunk {cid} (VLM={model_id}) — {t['row_label']} CH₄ {raw_value}{t['unit']}")

        # (2) exact-match fact, same VLM-read value + table region
        facts.append(Fact(
            fact_id=f"fact_{FACT_GENERATION}_{doc_id}_{t['page']}",
            entity=_entity(t["entity_question"]) or t["row_label"], parameter=t["parameter"],
            value=raw_value.replace(",", "."), raw_value=raw_value, unit=t["unit"],
            doc_id=doc_id, tenant_id="default", page_number=t["page"], bbox=bbox,
            confidence=0.9, source_text=f"{t['caption']} {t['row_label']} — CH₄ {raw_value}{t['unit']}.",
            extraction_method="llm", index_version="v1", generation_id=FACT_GENERATION,
        ))

    if facts:
        fstore.upsert(facts)
        print(f"[done] indexed {len(facts)} table cell(s) as chunk + fact (VLM-read, nothing hardcoded).")
    else:
        print("[done] nothing indexed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
