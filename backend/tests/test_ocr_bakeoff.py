"""Proves the bake-off LOGIC deterministically with fake engines — no real OCR needed.
Confirms: metrics correctness, manifest risk-coverage, and that HARD GATES exclude a
looping or bbox-less engine even when its CER would otherwise win."""
from __future__ import annotations


import yaml

from app.services.ocr_bakeoff import metrics as M
from app.services.ocr_bakeoff.engines.base import BaseEngine, EngineResult
from app.services.ocr_bakeoff.run import evaluate
from app.settings import REPO_ROOT

GOLD = "пористость коллектора составляет 18 % при проницаемости 25 мД"


def test_metrics_basics():
    assert M.cer(GOLD, GOLD) == 0.0
    assert M.cer(GOLD, "пористость") > 0.0
    rate, missed = M.number_match("содержание метана 98,50 % в газе", ["98,50"])
    assert rate == 1.0 and not missed
    assert M.repetition_failed("a b c d e f " * 30) is True
    assert M.formula_preservation("S = Sпор / Vобразца", "") == 1.0


def test_number_match_is_boundary_aware():  # P1-1 + P3a regression
    assert M.number_match("глубина 21 м", ["21"])[0] == 1.0
    assert M.number_match("глубина 210 м", ["21"])[0] == 0.0   # not a substring hit
    assert M.number_match("скважина 1521", ["21"])[0] == 0.0
    assert M.number_match("цена 198,50 руб", ["98,50"])[0] == 0.0
    assert M.number_match("метан 98,50 %", ["98,50"])[0] == 1.0
    assert M.number_match("сумма 98,50.", ["98,50"])[0] == 1.0  # P3a: trailing period must still match
    assert M.number_match("в 1859 г.", ["1859"])[0] == 1.0


def test_formula_heuristic_ignores_prose_slashes():  # P2-1 regression
    assert M.formula_preservation("и/или, скорость 60 км/ч", "") == 0.0
    assert M.formula_preservation("a^2 + b^2", "") == 1.0


def test_repetition_guard_catches_short_loops():  # P3-2
    assert M.repetition_failed("итого итого итого итого итого") is True


def test_deepseek_grounding_parser():  # P1: bbox no longer TODO
    from app.services.ocr_bakeoff.engines.grounding import parse_grounding
    raw = "вступление <|ref|>Заголовок<|/ref|><|det|>[[10, 20, 300, 60]]<|/det|> конец"
    clean, blocks, bboxes = parse_grounding(raw)
    assert len(blocks) == 1
    assert blocks[0].text == "Заголовок"
    assert blocks[0].bbox is not None and blocks[0].bbox.coord_space == "norm_1000"
    assert bboxes and "<|" not in clean and "Заголовок" in clean
    # P3b: nested/malformed tags must not leak into the block text
    _, nb, _ = parse_grounding("<|ref|>outer <|ref|>inner<|/ref|> tail<|/ref|><|det|>[[1,2,3,4]]<|/det|>")
    assert nb and "<|" not in nb[0].text


def test_manifest_covers_required_risks():
    man = yaml.safe_load((REPO_ROOT / "data/eval/ocr_pages.yaml").read_text(encoding="utf-8"))
    ids = {p["id"] for p in man["pages"]}
    assert {"A_p026", "B_p113", "B_p273", "B_p101"}.issubset(ids)  # formula/merged/numeric/figure
    assert any(p.get("expected_formula") for p in man["pages"])
    assert any(p.get("expected_table") for p in man["pages"])
    assert any(p.get("expected_numbers") for p in man["pages"])
    for p in man["pages"]:
        assert {"id", "doc", "pdf_page", "risk_tags", "reason"}.issubset(p.keys())


# ── fakes ────────────────────────────────────────────────────────────────────
class _Fake(BaseEngine):
    def __init__(self, name, text, grans=("block",), available=True):
        self.name = name
        self._text = text
        self._grans = grans
        self._ok = available

    def availability(self):
        return (self._ok, "" if self._ok else "fake-unavailable")

    def model_revision(self):
        return "fake-1"

    def _run_impl(self, image_path: str) -> EngineResult:
        return EngineResult(engine=self.name, available=True, text=self._text, markdown=self._text,
                            bboxes=[{"bbox": {"x0": 0, "y0": 0, "x1": 1, "y1": 1}, "granularity": g}
                                    for g in self._grans])


def test_hard_gates_and_primary_selection():
    pages = [{"id": "p1", "expected_numbers": ["18", "25"]}]
    gold = {"p1": GOLD}

    good = _Fake("good", GOLD, grans=("block", "line"))           # cer 0, usable bbox -> should win
    looping = _Fake("looping", GOLD + " " + ("x y z " * 40), grans=("block",))  # low cer-ish but loops
    nobbox = _Fake("nobbox", GOLD, grans=())                       # perfect text, NO bbox -> gated out
    pageonly = _Fake("pageonly", GOLD, grans=("page",))           # page-only bbox -> gated out
    cellonly = _Fake("cellonly", GOLD + ".", grans=("cell",))     # cell bbox IS usable -> passes gates
    dead = _Fake("dead", "", available=False)                     # unavailable

    report = evaluate([good, looping, nobbox, pageonly, cellonly, dead], pages,
                      image_for=lambda p: "fake.png", gold_for=lambda pid: gold.get(pid))

    eng = report["engines"]
    assert report["routes"]["text_ocr"]["engine"] == "good"  # cer 0 beats cellonly's tiny cer
    assert report["routes"]["table_formula"]["engine"] is None   # no engine showed table/formula
    assert report["routes"]["figure_vlm"]["engine"] is None      # no figure-term signal
    assert eng["looping"]["passes_gates"] is False           # repetition gate
    assert eng["looping"]["repetition_failures"] >= 1
    assert eng["nobbox"]["passes_gates"] is False            # usable-bbox gate (no bbox)
    assert eng["pageonly"]["passes_gates"] is False          # page-only is NOT usable
    assert eng["cellonly"]["passes_gates"] is True           # P1-2: cell bbox is usable
    assert eng["dead"]["operational"] is False               # operational gate
    assert eng["good"]["mean_cer"] == 0.0
