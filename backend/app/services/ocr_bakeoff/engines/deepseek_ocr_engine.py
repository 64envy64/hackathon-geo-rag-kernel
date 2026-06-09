"""DeepSeek-OCR-2 adapter. Bake-off candidate (Apache-2.0, 3B, grounding/bbox via the
`<|grounding|>` prompt). CUDA-only; unavailable on CPU/Mac -> reported. Two backends:
local transformers (needs GPU+weights) or a remote vLLM/OpenRouter OpenAI-compatible endpoint.

NOTE: VERIFY the grounding-prompt output parsing on the GPU box."""
from __future__ import annotations

import importlib.util

from .base import BaseEngine, EngineResult

GROUNDING_PROMPT = "<image>\n<|grounding|>Convert the document to markdown."


class DeepSeekOCREngine(BaseEngine):
    name = "deepseek-ocr-2"

    def __init__(self):
        self._model = None   # lazy: load weights ONCE, not per page
        self._tok = None

    def availability(self) -> tuple[bool, str]:
        if importlib.util.find_spec("torch") is None:
            return False, "torch not installed (CUDA build required)"
        try:
            import torch  # type: ignore
            if not torch.cuda.is_available():
                return False, "no CUDA device (DeepSeek-OCR-2 is CUDA-only)"
        except Exception as exc:  # noqa: BLE001
            return False, f"torch import failed: {exc}"
        if importlib.util.find_spec("transformers") is None:
            return False, "transformers not installed"
        return True, ""

    def model_revision(self) -> str:
        return "deepseek-ai/DeepSeek-OCR-2 (pin revision at build time)"

    def _run_impl(self, image_path: str) -> EngineResult:  # pragma: no cover - GPU box
        # VERIFY: load deepseek-ai/DeepSeek-OCR-2 via transformers (trust_remote_code),
        # run the grounding prompt, parse markdown + <|ref|>/<|det|> bbox spans.
        from transformers import AutoModel, AutoTokenizer  # type: ignore
        from PIL import Image  # type: ignore

        if self._model is None:
            rev = "main"  # pin a concrete revision hash at build time
            self._tok = AutoTokenizer.from_pretrained("deepseek-ai/DeepSeek-OCR-2",
                                                      trust_remote_code=True, revision=rev)
            self._model = AutoModel.from_pretrained("deepseek-ai/DeepSeek-OCR-2", trust_remote_code=True,
                                                    revision=rev).eval().cuda()
        image = Image.open(image_path).convert("RGB")
        out = self._model.infer(self._tok, prompt=GROUNDING_PROMPT, image=image)  # API per model card — VERIFY
        raw = out if isinstance(out, str) else out.get("text", "")
        # Parse <|ref|>..<|/ref|><|det|>[[x0,y0,x1,y1]]<|/det|> grounding spans -> blocks+bboxes.
        from .grounding import parse_grounding
        clean, blocks, bboxes = parse_grounding(raw)
        return EngineResult(engine=self.name, available=True, model_revision=self.model_revision(),
                            text=clean, markdown=raw, blocks=blocks, bboxes=bboxes, tables=[])
