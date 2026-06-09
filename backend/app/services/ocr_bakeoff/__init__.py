"""Reproducible OCR bake-off harness. Run:  python -m app.services.ocr_bakeoff.run
Picks a primary OCR engine BY NUMBER (CER) subject to HARD GATES (repetition, bbox, stability).
Engines that aren't installed report operational_status=unavailable — the harness never crashes.
"""
