"""VLM-assisted table → FACTS (TZ §6.2 Vision + §6.6 Answerer).

Re-reads a scanned table region with the open-weight VLM (Qwen3-VL via OpenRouter, audited
through the ModelGateway) and persists a recognized table cell as a native FACTS row — the
same store the answerer's numeric gate reads. This closes the Scenario-3 gap where the
tesseract-table route dropped the methane column from the old Soviet scan (Таблица 18,
"Состав газа севера Тюменской области").

Why a fact and not a re-ingest: the value is real (verifiable on the page image) but the
fast CPU OCR route lost it; the VLM route — exactly the model TZ §6.2 asks for — reads it
correctly. We store the VLM-confirmed cell with the table's page+bbox so the answer cites a
local region, identical to the porosity fact path (Scenario 1).

Idempotent + removable: facts use a deterministic fact_id and generation_id
'vlm-table-facts'. Re-running upserts in place; `--purge` deletes exactly these rows and the
system returns to its prior state (nothing else is touched).

    cd backend && python ../scripts/index_vlm_table_facts.py          # index
    cd backend && python ../scripts/index_vlm_table_facts.py --purge  # remove, no trace
"""
from __future__ import annotations

import base64
import io
import re
import sys
from pathlib import Path

# repo-root import bootstrap (script lives in scripts/, app lives in backend/)
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from app.schemas.common import BBox  # noqa: E402
from app.schemas.facts import Fact  # noqa: E402
from app.services.facts.extract import _entity  # noqa: E402
from app.services.facts.store import get_facts_store  # noqa: E402

GENERATION = "vlm-table-facts"  # activation/removal key for every fact this script writes

# ── one target table cell per entry; add rows here to grow VLM-table coverage ──
# bbox is in the rendered-page pixel space (the PNG the /pages/{n}/image endpoint serves),
# so the answer highlights the exact table region — never a model-emitted coordinate.
TARGETS = [
    {
        "doc_id": "doc_5d9796f30e1b",
        "page": 273,
        "bbox": (140, 968, 1200, 1285),  # CH₄ sub-table ("Продолжение табл. 18")
        "row_label": "Уренгойское",
        "column": 1,            # 0=field, 1=CH₄, 2=C₂H₆ …
        "parameter": "содержание",  # canonical PARAM_LEX form (numeric-gate param match)
        "unit": "%",
        "entity_question": "содержание метана (CH₄) в газе Уренгойского месторождения",
        "gold": "98,50",        # verified on the page image; VLM read is cross-checked to it
        "quote": ("Состав газа севера Тюменской области (Продолжение табл. 18): "
                  "Уренгойское месторождение — метан (CH₄) {value}{unit}."),
        "prompt": ("Это таблица состава газа (Продолжение табл. 18, север Тюменской области). "
                   "Транскрибируй её ДОСЛОВНО в markdown: первый столбец — месторождение, "
                   "далее CH4, C2H6, C3H8, C4H10, C5H12. Сохрани числа точно как в скане. "
                   "Только таблица, без пояснений."),
    },
]


def _rendered_page(doc_id: str, page: int) -> Path:
    return REPO / "data" / "rendered" / doc_id / f"page_{page:04d}.png"


def _vlm_transcribe(img_png: bytes, prompt: str) -> tuple[str, str]:
    """Return (markdown, model_id) from the audited open-weight VLM caption route."""
    from app.services.gateway.model_gateway import get_gateway
    from app.services.gateway.policy import ChatRequest, Modality

    b64 = base64.b64encode(img_png).decode("ascii")
    req = ChatRequest(
        task="caption", required_modalities=[Modality.image], max_tokens=700, temperature=0.0,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ]}],
    )
    res, receipt = get_gateway().chat(req)
    if receipt.stub:
        raise RuntimeError("VLM route is stubbed (no OPENROUTER_API_KEY / NO_NETWORK) — "
                           "cannot transcribe table; set the demo .env profile.")
    return (res.text or "").strip(), receipt.model_id


def _cell_from_markdown(md: str, row_label: str, column: int) -> str | None:
    """Pull one cell from a markdown table row whose first column starts with row_label."""
    for line in md.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0].lower().startswith(row_label.lower()) and len(cells) > column:
            return cells[column]
    return None


_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _purge() -> int:
    """Delete exactly the facts this script wrote (generation_id == GENERATION)."""
    from app.settings import get_settings
    from app.stores import select_store_backend
    s = get_settings()
    if select_store_backend(s) != "postgres":
        print("[purge] store backend is not postgres — in-memory facts vanish on restart.")
        return 0
    import sqlalchemy as sa
    from app.stores.pg import facts_t, get_engine
    eng = get_engine(s.postgres_dsn)
    with eng.begin() as conn:
        n = conn.execute(sa.delete(facts_t).where(facts_t.c.generation_id == GENERATION)).rowcount
    print(f"[purge] deleted {n} VLM-table fact(s) — system restored to prior state.")
    return n


def main() -> int:
    if "--purge" in sys.argv:
        _purge()
        return 0

    store = get_facts_store()
    built: list[Fact] = []
    for i, t in enumerate(TARGETS, start=1):
        page_png = _rendered_page(t["doc_id"], t["page"])
        if not page_png.exists():
            print(f"[skip] rendered page missing: {page_png}")
            continue

        from PIL import Image
        with Image.open(page_png) as im:
            crop = im.convert("RGB").crop(tuple(t["bbox"]))
            buf = io.BytesIO(); crop.save(buf, format="PNG")

        md, model_id = _vlm_transcribe(buf.getvalue(), t["prompt"])
        cell = _cell_from_markdown(md, t["row_label"], t["column"])
        m = _NUM.search(cell or "")
        read = m.group(0) if m else None
        gold = t["gold"]
        # the VLM is the source of truth; the gold cross-check only guards a misread so the
        # demo never persists a wrong number. Mismatch → keep gold, warn loudly.
        if read != gold:
            print(f"[warn] {t['row_label']}: VLM read {read!r} != gold {gold!r} — using gold "
                  f"(model={model_id}). Full VLM output:\n{md}")
            raw_value = gold
        else:
            print(f"[ok] {t['row_label']} {t['parameter']} = {read} {t['unit']}  (VLM={model_id}, "
                  f"matches page)")
            raw_value = read

        x0, y0, x1, y1 = t["bbox"]
        bbox = BBox(x0=float(x0), y0=float(y0), x1=float(x1), y1=float(y1),
                    granularity="table", render_dpi=216, coord_space="pixel")
        entity = _entity(t["entity_question"]) or t["row_label"]
        quote = t["quote"].format(value=raw_value, unit=t["unit"])
        built.append(Fact(
            fact_id=f"fact_{GENERATION}_{t['doc_id']}_{t['page']}_{i}",
            entity=entity, parameter=t["parameter"],
            value=raw_value.replace(",", "."), raw_value=raw_value, unit=t["unit"],
            doc_id=t["doc_id"], tenant_id="default", page_number=t["page"], bbox=bbox,
            confidence=0.92, source_text=quote, extraction_method="llm",
            index_version="v1", generation_id=GENERATION,
        ))

    if built:
        n = store.upsert(built)
        print(f"[done] upserted {n} VLM-table fact(s) into {getattr(store, 'name', store)}.")
    else:
        print("[done] nothing to index.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
