"""Locate the Tesseract binary (especially on Windows) and configure pytesseract once.

Host installs often omit tesseract from PATH (e.g. `C:\\Program Files\\Tesseract-OCR`).
Docker images install via apt and are already on PATH. Override with TESSERACT_CMD.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

_CONFIGURED = False


def _windows_candidates() -> list[Path]:
    roots: list[Path] = []
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        v = os.environ.get(key)
        if v:
            roots.append(Path(v) / "Tesseract-OCR")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "Programs" / "Tesseract-OCR")
    return [r / "tesseract.exe" for r in roots]


def resolve_tesseract_binary() -> str | None:
    for env_key in ("TESSERACT_CMD", "TESSERACT_PATH"):
        raw = os.environ.get(env_key)
        if raw and Path(raw).exists():
            return str(Path(raw).resolve())
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in _windows_candidates():
        if candidate.is_file():
            return str(candidate.resolve())
    return None


def _ensure_tessdata_prefix(tesseract_bin: str) -> None:
    if os.environ.get("TESSDATA_PREFIX"):
        return
    parent = Path(tesseract_bin).parent
    tessdata = parent / "tessdata"
    if tessdata.is_dir():
        # Tesseract expects prefix directory containing tessdata/
        os.environ["TESSDATA_PREFIX"] = str(parent) + os.sep


def ensure_tesseract_configured() -> bool:
    """Return True when pytesseract is importable and points at a real binary."""
    global _CONFIGURED
    binary = resolve_tesseract_binary()
    if not binary:
        return False
    try:
        import pytesseract  # type: ignore
    except ImportError:
        return False
    _ensure_tessdata_prefix(binary)
    if pytesseract.pytesseract.tesseract_cmd != binary:
        pytesseract.pytesseract.tesseract_cmd = binary
    _CONFIGURED = True
    return True


def tesseract_unavailable_reason() -> str:
    binary = resolve_tesseract_binary()
    if binary is None:
        return ("tesseract binary not found (install: apt/brew/choco/winget; "
                "or set TESSERACT_CMD to tesseract.exe)")
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return "pytesseract not installed (uv sync --extra ingest)"
    return ""
