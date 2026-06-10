# Shared shell env for reproducible runs (source from other scripts).
export PYTHONIOENCODING=utf-8
export PYTHONUTF8=1
# uv on Windows Git Bash
export PATH="${HOME}/.local/bin:${PATH}"

# Windows host Tesseract: the UB-Mannheim silent install ships eng/osd only. If a user
# tessdata dir holds rus.traineddata, point Tesseract at it (portable; no-op elsewhere).
# Containers install tesseract-ocr-rus on PATH, so this never triggers there.
if [[ -z "${TESSDATA_PREFIX:-}" && -f "${HOME}/.tessdata/rus.traineddata" ]]; then
  if command -v cygpath >/dev/null 2>&1; then
    export TESSDATA_PREFIX="$(cygpath -w "${HOME}/.tessdata")"
  else
    export TESSDATA_PREFIX="${HOME}/.tessdata"
  fi
fi
# Put a Program Files Tesseract on PATH for Git Bash if present (binary auto-resolves anyway).
if [[ -x "/c/Program Files/Tesseract-OCR/tesseract.exe" ]]; then
  export PATH="/c/Program Files/Tesseract-OCR:${PATH}"
fi
