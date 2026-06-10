"""Ollama VLM engine (gemma3:4b) — the figure_vlm route candidate. Finds figure regions via
the Docling layout (shared class-level converter — one model load per process), crops up to
4 figures and asks a local gemma3 (OpenAI-compatible REST via httpx, zero proprietary SDKs)
for a short Russian description of each.

availability() is honest and fast: egress must be allowed (NO_NETWORK=false) AND the Ollama
endpoint must list a gemma3 model (2s probe). Never crashes: every per-crop failure degrades
to an EngineResult error/warning per the BaseEngine contract.
"""
from __future__ import annotations

import base64
import io

from app.logging_config import get_logger

from .base import BaseEngine, EngineResult
from .docling_engine import DoclingEngine

log = get_logger("ocr.ollama_vlm")

_RU_PROMPT = ("Опиши кратко (1-2 предложения) что изображено: тип (карта/разрез/график/схема), "
              "оси/легенда, ключевые объекты.")
_RU_PAGE_PROMPT = ("Опиши кратко страницу как графический материал для геологического поиска: "
                   "есть ли карта, разрез, схема, таблица, подписи, ключевые объекты и числа.")
_MAX_FIGURES = 4


def _openai_base(url: str) -> str:
    """Normalize the Ollama base URL to the OpenAI-compatible /v1 root."""
    u = (url or "").rstrip("/")
    return u if u.endswith("/v1") else u + "/v1"


class OllamaVLMEngine(BaseEngine):
    name = "gemma3-vlm"
    model = "gemma3:4b"

    def availability(self) -> tuple[bool, str]:
        from app.settings import get_settings

        s = get_settings()
        if not s.egress_allowed:
            return False, "NO_NETWORK=true — сетевые вызовы запрещены (Ollama VLM отключён)"
        import httpx

        base = _openai_base(s.ollama_base_url)
        try:
            r = httpx.get(f"{base}/models", timeout=2.0)
            r.raise_for_status()
            ids = [str(m.get("id", "")) for m in r.json().get("data", [])]
        except Exception as exc:  # noqa: BLE001 — probe failure is an honest 'unavailable'
            return False, f"ollama unreachable at {base}: {type(exc).__name__}: {exc}"
        if not any("gemma3" in mid for mid in ids):
            return False, f"gemma3 не загружена в ollama (ollama pull {self.model}); models={ids[:8]}"
        return True, ""

    def model_revision(self) -> str:
        return f"ollama {self.model}"

    def _run_impl(self, image_path: str) -> EngineResult:
        import httpx
        from PIL import Image  # type: ignore

        from app.schemas.common import BBox
        from app.schemas.parsed import Block, BlockType
        from app.settings import get_settings

        # Figure regions come from the Docling layout when available. If Docling artifacts are not
        # cached on this box, fall back to one full-page VLM description with a page-sized bbox:
        # still useful for figure retrieval, still locally citable, and never silently disabled.
        layout = DoclingEngine().run(image_path)
        figures = []
        captions = []
        layout_note = ""
        if layout.available and not layout.error:
            figures = [b for b in layout.blocks if b.type == BlockType.figure and b.bbox][:_MAX_FIGURES]
            # keep docling caption blocks nearby (they anchor the figure descriptions)
            captions = [b.model_copy() for b in layout.blocks if b.type == BlockType.caption]
        elif not layout.available:
            layout_note = f"docling layout unavailable: {layout.unavailable_reason}"
            log.warning("ollama_vlm_page_fallback", reason=layout_note)
        elif layout.error:
            layout_note = f"docling layout error: {layout.error}"
            log.warning("ollama_vlm_page_fallback", reason=layout_note)

        base = _openai_base(get_settings().ollama_base_url)
        blocks: list[Block] = []
        errors: list[str] = []
        described = 0
        with Image.open(image_path) as im:
            rgb = im.convert("RGB")
            if figures:
                regions = [(fig.bbox, _RU_PROMPT) for fig in figures]
            else:
                regions = [(BBox(x0=0, y0=0, x1=rgb.width, y1=rgb.height,
                                 granularity="block", coord_space="pixel"), _RU_PAGE_PROMPT)]
            for bb, prompt in regions:
                box = (max(0, int(bb.x0)), max(0, int(bb.y0)),
                       min(rgb.width, int(bb.x1)), min(rgb.height, int(bb.y1)))
                if box[2] - box[0] < 8 or box[3] - box[1] < 8:
                    continue
                buf = io.BytesIO()
                rgb.crop(box).save(buf, format="PNG")
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                payload = {
                    "model": self.model,
                    "temperature": 0.2,
                    "max_tokens": 200,
                    "messages": [{
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url",
                             "image_url": {"url": f"data:image/png;base64,{b64}"}},
                        ],
                    }],
                }
                try:
                    r = httpx.post(f"{base}/chat/completions", json=payload, timeout=120.0)
                    r.raise_for_status()
                    desc = (r.json()["choices"][0]["message"]["content"] or "").strip()
                except Exception as exc:  # noqa: BLE001 — per-crop failure must not crash the page
                    errors.append(f"{type(exc).__name__}: {exc}")
                    log.warning("ollama_vlm_crop_failed", error=str(exc), box=list(box))
                    continue
                if not desc:
                    continue
                described += 1
                blocks.append(Block(type=BlockType.figure, text=desc, markdown=desc,
                                    bbox=bb, confidence=0.5, source_engine=self.name))

        blocks.extend(captions)
        error = None
        if described == 0 and errors:
            error = "все вызовы gemma3 не удались: " + "; ".join(errors[:3])
        text = "\n".join(b.text for b in blocks if b.text)
        bboxes = [{"bbox": b.bbox.model_dump(), "granularity": b.bbox.granularity}
                  for b in blocks if b.bbox is not None]
        return EngineResult(engine=self.name, available=True, model_revision=self.model_revision(),
                            text=text, markdown=text, blocks=blocks, bboxes=bboxes,
                            error=error)
