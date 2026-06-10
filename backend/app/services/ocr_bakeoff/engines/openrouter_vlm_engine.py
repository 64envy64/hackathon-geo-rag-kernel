"""OpenRouter VLM engine — the remote figure_vlm route candidate (TZ 6.2, Vision module).

Routes figure captioning through the ModelGateway (policy-as-code + route receipts), so every
VLM call is open-weight-checked and audited exactly like the answerer/extractor. The gateway
picks the caption-role endpoint (default: an INSTRUCT Qwen3-VL, no reasoning-token waste).

Figure regions come from the Docling layout when available; otherwise one full-page caption with
a page-sized bbox (still locally citable, never silently disabled). availability() is network-free
(pure policy + settings), so the bake-off / ingest can decide the route without a probe call.
Every per-crop failure degrades to an EngineResult error/warning per the BaseEngine contract.
"""
from __future__ import annotations

import base64
import io

from app.logging_config import get_logger

from .base import BaseEngine, EngineResult
from .docling_engine import DoclingEngine

log = get_logger("ocr.openrouter_vlm")

_RU_PROMPT = ("Опиши кратко (1-2 предложения) что изображено: тип (карта/разрез/график/схема/"
              "таблица), оси/легенда, ключевые объекты (скважины, пласты, изолинии) и числа.")
_RU_PAGE_PROMPT = ("Опиши кратко страницу как графический материал для геологического поиска: "
                   "есть ли карта, разрез, схема, таблица, подписи, ключевые объекты и числа.")
_MAX_FIGURES = 4
_MAX_SIDE = 1280   # downscale crops before base64 to keep payloads small/fast


class OpenRouterVLMEngine(BaseEngine):
    name = "openrouter-vlm"

    def _caption_request(self):
        from app.services.gateway.policy import ChatRequest, Modality
        return ChatRequest(task="caption", required_modalities=[Modality.image])

    def availability(self) -> tuple[bool, str]:
        from app.settings import InferenceMode, get_settings

        s = get_settings()
        if s.inference_mode != InferenceMode.remote:
            return False, "INFERENCE_MODE != remote (OpenRouter VLM route disabled)"
        if not s.egress_allowed:
            return False, "NO_NETWORK=true — сетевые вызовы запрещены (OpenRouter VLM отключён)"
        if not s.openrouter_api_key:
            return False, "OPENROUTER_API_KEY не задан (ключ только в local .env)"
        from app.services.gateway.model_gateway import PolicyError, get_gateway
        gw = get_gateway()
        try:
            ep = gw.select(self._caption_request())
        except PolicyError as exc:
            return False, f"нет VLM-endpoint для caption: {exc}"
        if gw.route_is_stub(ep):
            return False, "VLM-маршрут был бы застаблен (нет ключа/сети)"
        return True, ""

    def model_revision(self) -> str:
        from app.services.gateway.model_gateway import PolicyError, get_gateway
        try:
            ep = get_gateway().select(self._caption_request())
            return f"openrouter {ep.model_id}"
        except PolicyError:
            return "openrouter (no caption endpoint)"

    def _caption(self, b64: str, prompt: str) -> str:
        from app.services.gateway.model_gateway import get_gateway
        from app.services.gateway.policy import ChatRequest, Modality

        req = ChatRequest(
            task="caption",
            required_modalities=[Modality.image],
            max_tokens=512,
            temperature=0.2,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }],
        )
        result, _receipt = get_gateway().chat(req)   # audited route-receipt per call
        return (result.text or "").strip()

    def _run_impl(self, image_path: str) -> EngineResult:
        from PIL import Image  # type: ignore

        from app.schemas.common import BBox
        from app.schemas.parsed import Block, BlockType

        # Figure regions from the Docling layout when present; else a single full-page caption.
        layout = DoclingEngine().run(image_path)
        figures = []
        captions = []
        if layout.available and not layout.error:
            figures = [b for b in layout.blocks if b.type == BlockType.figure and b.bbox][:_MAX_FIGURES]
            captions = [b.model_copy() for b in layout.blocks if b.type == BlockType.caption]
        elif not layout.available:
            log.info("openrouter_vlm_page_fallback", reason=layout.unavailable_reason)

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
                crop = rgb.crop(box)
                crop.thumbnail((_MAX_SIDE, _MAX_SIDE))
                buf = io.BytesIO()
                crop.save(buf, format="PNG")
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                try:
                    desc = self._caption(b64, prompt)
                except Exception as exc:  # noqa: BLE001 — per-crop failure must not crash the page
                    errors.append(f"{type(exc).__name__}: {exc}")
                    log.warning("openrouter_vlm_crop_failed", error=str(exc), box=list(box))
                    continue
                if not desc:
                    continue
                described += 1
                blocks.append(Block(type=BlockType.figure, text=desc, markdown=desc,
                                    bbox=bb, confidence=0.5, source_engine=self.name))

        blocks.extend(captions)
        error = None
        if described == 0 and errors:
            error = "все VLM-вызовы не удались: " + "; ".join(errors[:3])
        text = "\n".join(b.text for b in blocks if b.text)
        bboxes = [{"bbox": b.bbox.model_dump(), "granularity": b.bbox.granularity}
                  for b in blocks if b.bbox is not None]
        return EngineResult(engine=self.name, available=True, model_revision=self.model_revision(),
                            text=text, markdown=text, blocks=blocks, bboxes=bboxes, error=error)
