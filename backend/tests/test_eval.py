"""Eval harness: the baseline ladder runs offline on a synthetic corpus and the model-INDEPENDENT
metrics (retrieval recall, citation accuracy, correct abstention, graph routing) move in the
expected direction — graph routing only when the 'full' rung enables it; abstention correct when
retrieval is genuinely empty. Answer-content metrics need a real LLM and are reported as None."""
from __future__ import annotations

from app.schemas.common import BBox
from app.schemas.parsed import Block, BlockType, ParsedPage
from app.services.eval.run import LADDER, EvalQuestion, _gold_number_present, render_md, run_eval
from app.services.indexing.build import index_parsed_document
from app.services.parsing.parsed_adapter import build_parsed_document


def test_gold_number_match_is_standalone_not_substring():
    assert _gold_number_present("18", "пористость 18 %") is True
    assert _gold_number_present("18", "значение 180 единиц") is False   # NOT a substring hit
    assert _gold_number_present("0,72", "насыщенность 0.72 д.ед.") is True  # , -> . normalized


def _doc(doc_id: str, text: str):
    b = Block(block_id="b0", page_id="p", page_number=1, type=BlockType.paragraph, text=text,
              bbox=BBox(x0=1, y0=2, x1=9, y1=8), confidence=0.9, reading_order=0)
    return build_parsed_document(doc_id, [ParsedPage(page_id="p", doc_id=doc_id, page_number=1,
                                                     width=100, height=100, blocks=[b])])


def _seed_corpus():
    index_parsed_document(_doc("docA", "Пористость коллектора составляет 18 %."))
    index_parsed_document(_doc("docB", "В скважине 247 вскрыт пласт БС10; нефтенасыщенность пласта БС10 составляет 0,72."))


def _questions():
    return [
        EvalQuestion(id="q_fact", question="Какая пористость коллектора?",
                     expected_pages=[1], answerable=True, qtype="factoid"),
        EvalQuestion(id="q_hop", question="что известно про пласт БС10 и скважину 247?",
                     expected_pages=[1], answerable=True, qtype="multi_hop"),
        # filtered to a non-existent doc -> retrieval is genuinely empty -> must abstain
        EvalQuestion(id="q_abstain", question="какой дебит скважины 999?",
                     answerable=False, qtype="factoid", doc_ids=["__none__"]),
    ]


def test_ladder_reports_five_baselines_and_metrics():
    _seed_corpus()
    report = run_eval(_questions())
    assert report["n_questions"] == 3
    assert list(report["baselines"].keys()) == [name for name, _ in LADDER]
    # render is non-empty and tabular
    md = render_md(report)
    assert "baseline" in md and "| full |" in md


def test_full_rung_retrieves_cites_and_routes_graph():
    _seed_corpus()
    report = run_eval(_questions())
    full = report["baselines"]["full"]
    # the two answerable questions' expected pages are retrieved and cited
    assert full["retrieval_recall"] == 1.0
    assert full["citation_accuracy"] == 1.0
    # the single multi-hop question routes through the graph on the full rung
    assert full["graph_routed"] == 1.0


def test_graph_routing_is_off_until_the_full_rung_enables_it():
    _seed_corpus()
    report = run_eval(_questions())
    # rungs below 'full' have use_graph=False -> no routing regardless of the question
    for rung in ("bm25", "dense", "hybrid", "hybrid+rerank"):
        assert report["baselines"][rung]["graph_routed"] == 0.0


def test_abstention_correct_on_empty_retrieval_across_all_rungs():
    _seed_corpus()
    report = run_eval(_questions())
    # every rung must get the unanswerable (doc-filtered-to-nothing) question right;
    # the two answerable questions are answered (stub LLM) -> all three abstention-correct
    for rung, _ in LADDER:
        assert report["baselines"][rung]["abstention_correct"] == 1.0


def test_answer_content_metrics_gated_off_under_stub_even_with_gold():
    _seed_corpus()
    # gold fields ARE populated; under the stub they must STILL be None (gate is on the gateway,
    # not on empty fields) -> the harness never scores against placeholder LLM text.
    qs = [EvalQuestion(id="q_gold", question="Какая пористость коллектора?",
                       expected_pages=[1], qtype="factoid",
                       expected_answer_contains=["пористость", "18"], gold_value="18")]
    report = run_eval(qs)  # default gateway_model="stub"
    assert report["content_metrics_assessed"] is False
    row = report["baselines"]["full"]["per_question"][0]
    assert row["answer_contains"] is None
    assert row["numeric_correct"] is None


def test_content_metrics_assessed_when_real_gateway_labelled():
    _seed_corpus()
    qs = [EvalQuestion(id="q_gold", question="Какая пористость коллектора?",
                       expected_pages=[1], qtype="factoid", gold_value="18")]
    report = run_eval(qs, gateway_model="remote (live LLM)")
    assert report["content_metrics_assessed"] is True
    # now the metric is COMPUTED (True/False), not suppressed to None — stub text won't contain "18"
    row = report["baselines"]["full"]["per_question"][0]
    assert row["numeric_correct"] in (True, False)
