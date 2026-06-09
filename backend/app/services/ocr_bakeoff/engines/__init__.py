from .base import BaseEngine, EngineResult
from .tesseract_engine import TesseractEngine
from .paddleocr_vl_engine import PaddleOCRVLEngine
from .mineru_engine import MinerUEngine
from .deepseek_ocr_engine import DeepSeekOCREngine

# Order = bake-off candidate order. Tesseract is the CPU baseline / safety-net.
ALL_ENGINES = [PaddleOCRVLEngine, MinerUEngine, DeepSeekOCREngine, TesseractEngine]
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
           "TesseractEngine", "PaddleOCRVLEngine", "MinerUEngine", "DeepSeekOCREngine"]
