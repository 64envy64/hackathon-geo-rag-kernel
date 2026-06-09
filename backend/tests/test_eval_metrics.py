from __future__ import annotations

from app.services.eval.metrics import cer, citation_accuracy, correct_abstention


def test_cer_perfect_and_errors():
    assert cer("пористость", "пористость") == 0.0
    assert cer("пористость", "пориспость") > 0.0


def test_citation_accuracy():
    assert citation_accuracy([26], [26]) == 1.0
    assert citation_accuracy([10], [26]) == 0.0


def test_correct_abstention():
    assert correct_abstention(answered=False, answerable=False) is True   # right to refuse
    assert correct_abstention(answered=True, answerable=False) is False   # hallucinated
