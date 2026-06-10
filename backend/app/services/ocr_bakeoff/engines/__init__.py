from .base import BaseEngine, EngineResult
from .docling_engine import DoclingEngine
from .tesseract_engine import TesseractEngine
from .tesseract_table_engine import TesseractTableEngine
from .paddleocr_vl_engine import PaddleOCRVLEngine
from .mineru_engine import MinerUEngine
from .deepseek_ocr_engine import DeepSeekOCREngine
from .ollama_vlm_engine import OllamaVLMEngine

# Order = bake-off candidate order ('auto' route = FIRST operational engine here).
# Tesseract text/table routes are cheap CPU baselines; Docling/TableFormer remains available
# as an opt-in heavyweight candidate (`DOCLING_BAKEOFF=1`). The Ollama VLM is last
# (figure-description role, not a text engine).
ALL_ENGINES = [TesseractEngine, TesseractTableEngine, DoclingEngine, PaddleOCRVLEngine,
               MinerUEngine, DeepSeekOCREngine, OllamaVLMEngine]
_NAME_TO_ENGINE = {E().name: E for E in ALL_ENGINES}


def get_engine_by_name(name: str):
    E = _NAME_TO_ENGINE.get(name)
    return E() if E else None


def first_operational_engine():
    for E in ALL_ENGINES:
        e = E()
        if e.availability()[0]:
            return e
    return None


__all__ = ["BaseEngine", "EngineResult", "ALL_ENGINES", "get_engine_by_name", "first_operational_engine",
           "DoclingEngine", "TesseractEngine", "TesseractTableEngine", "PaddleOCRVLEngine",
           "MinerUEngine", "DeepSeekOCREngine", "OllamaVLMEngine"]
