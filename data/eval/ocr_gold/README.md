# OCR gold — MANUAL transcription protocol

**Hard rule: gold is human-transcribed OR born-digital. No LLM-generated gold, no OCR-generated
gold.** An LLM (incl. the OCR engines under test, and any chat model) must never author the
reference text it is later scored against — that would make CER meaningless.

**Two valid gold sources:**
- *Human transcription* — required for SCANNED pages with no text layer (A_*, B_* here).
- *Born-digital text layer* — the publisher's own embedded text, extracted via PyMuPDF
  `get_text()`. Valid (and stronger than human transcription) because it is neither OCR nor
  LLM output. Used for `C_*` (the open-access NGTP report, born-digital). This lets the
  bake-off compute REAL Tesseract CER on a Russian field report without a human in the loop.

## How to create gold
1. Open the rendered page `data/eval/ocr_pages_rendered/<id>.png` (produced by the runner).
2. Type what a human reads, into `data/eval/ocr_gold/<id>.txt`, UTF-8.
3. Transcription conventions:
   - Preserve reading order, line breaks as on the page.
   - Keep Russian exactly (ё stays ё; do not "fix" the author's spelling).
   - Numbers/units exactly as printed: `98,50 %`, `21 м`, `1859 г.`.
   - For tables: one row per line, cells separated by ` | `; repeat a merged header cell on
     each spanned row so structure is checkable.
   - For formulas: write a plain-text/LaTeX-ish rendering, e.g. `S = Sпор / Vобразца`.
   - For figures: transcribe only the printed caption + visible labels, not your interpretation.
4. Leave the file ABSENT or EMPTY if not yet transcribed — the runner reports `no_gold` for
   that page and excludes it from CER (it still reports number-match/bbox/latency/repetition).

## Coverage target
Minimum: the `verified: true` pages in `ocr_pages.yaml`. Priority for trustworthy CER:
`A_p006` (text), `A_p026` (formula), `B_p113` (merged table), `B_p273` (numeric table),
`B_p101` (figure caption). Have ≥2 annotators on at least 3 pages and note disagreements.
