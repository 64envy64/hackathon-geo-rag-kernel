"""FACTS exact-match route: extraction, generation-versioned store (replace-on-reingest),
query lookup, and the post-generation NUMERIC GATE (a hallucinated number is dropped/abstained)."""
from __future__ import annotations

from app.schemas.common import BBox
from app.schemas.facts import Fact
from app.schemas.parsed import Block, BlockType, ParsedDocument, ParsedPage
from app.schemas.query import QueryFilters, QueryRequest, RetrievalTrace, RetrievedChunk
from app.services.answer.answerer import answer_question
from app.services.answer.grounding import grounded_numbers, ungrounded_numbers
from app.services.facts.extract import extract_facts
from app.services.facts.lookup import facts_for_query
from app.services.facts.store import InMemoryFactsStore
from app.services.parsing.parsed_adapter import build_parsed_document


def _doc(text: str, doc_id: str = "docF") -> ParsedDocument:
    b = Block(block_id="b0", page_id="p", page_number=53, type=BlockType.paragraph, text=text,
              bbox=BBox(x0=1, y0=2, x1=3, y1=4), confidence=0.9, reading_order=0)
    return build_parsed_document(doc_id, [ParsedPage(page_id="p", doc_id=doc_id, page_number=53,
                                                     width=100, height=100, blocks=[b])])


def test_extract_numeric_in_prose():
    facts = extract_facts(_doc("Пористость пласта БС10 составляет 18 %."), generation_id="g1")
    assert facts
    f = next(f for f in facts if f.parameter == "пористость")
    assert f.value == "18" and f.unit and "%" in f.unit
    assert "БС10" in f.entity
    assert f.page_number == 53 and f.bbox is not None       # local citation target
    assert f.generation_id == "g1"


def test_well_abbreviation_links_value_to_well():
    # real-OCR bug: 'скв. 153' was split by the sentence-splitter at 'скв.', orphaning '153' so the
    # value lost its well link. Now the abbreviation is protected and the entity is canonicalized.
    facts = extract_facts(_doc("В скв. 153 на глубине 2665,65 м вскрыта порода."), generation_id="g1")
    f = next(f for f in facts if f.parameter == "глубина")
    assert f.value == "2665.65"
    assert f.entity == "скважина 153"


def test_suite_entity_linked_and_canonical():
    facts = extract_facts(
        _doc("Средняя пластовая температура баженовской свиты составляет 105 °С."), generation_id="g1")
    f = next(f for f in facts if f.parameter == "температура")
    assert f.entity == "баженовская свита"


def test_facts_for_query_matches_canonical_well():
    # query says 'в скважине 601', fact text said 'скв. 601' — both canonicalize to 'скважина 601'
    store = InMemoryFactsStore()
    store.upsert(extract_facts(_doc("В скв. 601 эффективная пористость определена 6,4%."), generation_id="g1"))
    facts = facts_for_query(QueryRequest(question="Какая пористость в скважине 601?"), store)
    assert facts and facts[0].value == "6.4" and facts[0].entity == "скважина 601"


def test_facts_store_replace_on_reingest():
    store = InMemoryFactsStore()
    store.upsert(extract_facts(_doc("Пористость 18 %."), generation_id="g1"))
    n_g2 = store.upsert(extract_facts(_doc("Пористость 20 %."), generation_id="g2"))
    store.deactivate_document_except("docF", "g2")          # retire g1
    assert store.count() == n_g2                            # only latest generation active
    # the stale "18" fact is no longer returned
    vals = {f.value for f in store.lookup(parameter="пористость")}
    assert vals == {"20"}


def test_facts_for_query_finds_parameter():
    store = InMemoryFactsStore()
    store.upsert(extract_facts(_doc("Нефтенасыщенность пласта БС10 составляет 0,72."), generation_id="g1"))
    facts = facts_for_query(QueryRequest(question="Какая нефтенасыщенность пласта БС10?"), store)
    assert facts and facts[0].value == "0.72"
    assert facts_for_query(QueryRequest(question="Что такое нефть?"), store) == []   # no parameter -> []


def test_numeric_gate_helpers():
    f = Fact(fact_id="x", parameter="пористость", value="18", raw_value="18", doc_id="d", page_number=1)
    grounded = grounded_numbers([f], ["в интервале 2510-2535 м"])
    assert "18" in grounded and "2510" in grounded
    assert ungrounded_numbers("пористость 18 %", grounded) == set()
    assert ungrounded_numbers("пористость 99 %", grounded) == {"99"}


# ── numeric gate end-to-end via a fake gateway ──
class _FakeResult:
    def __init__(self, obj):
        self.obj = obj
        self.text = obj.get("answer", "")


class _FakeReceipt:
    receipt_id = "rcpt_fake"
    egress_mode = "none"


class _FakeGateway:
    def __init__(self, answer, claim):
        self._obj = {"answer": answer, "claims": [{"claim_text": claim, "citation_ids": []}]}

    def chat(self, req):
        return _FakeResult(self._obj), _FakeReceipt()


def _trace_with_chunk(text):
    return RetrievalTrace(route="table", candidates=[
        RetrievedChunk(chunk_id="c1", doc_id="docF", page_number=53, score=1.0, text=text,
                       bbox=BBox(x0=1, y0=2, x1=3, y1=4))])


def test_numeric_gate_abstains_on_hallucinated_number(monkeypatch):
    import app.services.answer.answerer as A
    # chunk text grounds NO number; model invents "99"
    monkeypatch.setattr(A, "get_gateway", lambda: _FakeGateway("Пористость равна 99 %.", "Пористость равна 99 %."))
    ans = answer_question(QueryRequest(question="Какая пористость?"), _trace_with_chunk("текст без чисел"))
    assert ans.grounding_status.value == "insufficient_evidence"   # ungrounded number -> abstain


def test_numeric_gate_keeps_grounded_number(monkeypatch):
    import app.services.answer.answerer as A
    monkeypatch.setattr(A, "get_gateway", lambda: _FakeGateway("Пористость равна 18 %.", "Пористость равна 18 %."))
    ans = answer_question(QueryRequest(question="Какая пористость?"),
                          _trace_with_chunk("Пористость коллектора 18 %."))
    assert ans.grounding_status.value != "insufficient_evidence"
    assert "18" in ans.answer


def test_numbers_in_excludes_entity_and_ref_ids():  # P1: БС10/скв.247 must not be claims
    from app.services.answer.grounding import numbers_in
    assert numbers_in("В скважине 247 нефтенасыщенность пласта БС10 составляет 0,72") == {"0.72"}
    assert numbers_in("CH4, м3, №247, скв. 247, Ю1-3, стр.99, табл. 7") == set()
    assert numbers_in("В скв. № 247 нефтенасыщенность пласта БС-10 составляет 0,72") == {"0.72"}
    assert numbers_in("скважина N 247, скважина No. 248, горизонт Ю-1") == set()
    assert numbers_in("пористость 18,5 % и проницаемость 120 мД") == {"18.5", "120"}
    assert numbers_in("дебит 30 000 м3") == {"30000"}   # NBSP thousands joined, м3 excluded
    assert numbers_in("добыча 1 000 000 м3") == {"1000000"}  # narrow NBSP thousands joined
    assert numbers_in("значение99 и 18 %") == {"18"}          # word+digit not a value; 18 kept
    # P1: a value glued to a Cyrillic unit is STILL a value (must stay checkable by the gate)
    assert numbers_in("Глубина 1500м, дебит 99мД") == {"1500", "99"}
    assert numbers_in("0,72кг") == {"0.72"}                   # P2: decimal+unit not truncated to 0


def test_gate_passes_bs10_skv247_demo_case(monkeypatch):  # the flagship demo answer
    import app.services.answer.answerer as A
    txt = "В скважине 247 нефтенасыщенность пласта БС10 составляет 0,72."
    monkeypatch.setattr(A, "get_gateway", lambda: _FakeGateway(txt, txt))
    fact = Fact(fact_id="f", parameter="нефтенасыщенность", value="0.72", raw_value="0,72",
                doc_id="docF", page_number=53, bbox=BBox(x0=1, y0=2, x1=3, y1=4))
    trace = RetrievalTrace(route="table", facts=[fact], candidates=[])
    ans = answer_question(QueryRequest(question="нефтенасыщенность пласта БС10 в скважине 247?"), trace)
    assert ans.grounding_status.value != "insufficient_evidence"   # 0,72 grounded; 247/БС10 not claims
    assert "0,72" in ans.answer or "0.72" in ans.answer


def test_gate_passes_hyphenated_bs10_and_spaced_well_id(monkeypatch):
    import app.services.answer.answerer as A
    txt = "В скв. № 247 нефтенасыщенность пласта БС-10 составляет 0,72."
    monkeypatch.setattr(A, "get_gateway", lambda: _FakeGateway(txt, txt))
    fact = Fact(fact_id="f", parameter="нефтенасыщенность", value="0.72", raw_value="0,72",
                doc_id="docF", page_number=53, bbox=BBox(x0=1, y0=2, x1=3, y1=4))
    trace = RetrievalTrace(route="table", facts=[fact], candidates=[])
    ans = answer_question(QueryRequest(question="нефтенасыщенность пласта БС-10 в скв. №247?"), trace)
    assert ans.grounding_status.value != "insufficient_evidence"


def test_numeric_gate_requires_matching_parameter_and_unit(monkeypatch):  # P2
    import app.services.answer.answerer as A
    monkeypatch.setattr(A, "get_gateway", lambda: _FakeGateway("Пористость равна 99 %.",
                                                               "Пористость равна 99 %."))
    ans = answer_question(QueryRequest(question="Какая пористость?"),
                          _trace_with_chunk("Глубина составляет 99 м."))
    assert ans.grounding_status.value == "insufficient_evidence"


def test_gate_catches_value_glued_to_cyrillic_unit(monkeypatch):  # P1 bypass regression
    import app.services.answer.answerer as A
    # model invents "1500м" glued to the unit; chunk grounds no number -> must abstain
    monkeypatch.setattr(A, "get_gateway", lambda: _FakeGateway("Глубина 1500м.", "Глубина 1500м."))
    ans = answer_question(QueryRequest(question="Какая глубина?"), _trace_with_chunk("текст без чисел"))
    assert ans.grounding_status.value == "insufficient_evidence"


def test_gate_not_grounded_by_page_or_figure_ref(monkeypatch):  # P1 bypass regression
    import app.services.answer.answerer as A
    monkeypatch.setattr(A, "get_gateway", lambda: _FakeGateway("Пористость равна 99 %.", "Пористость равна 99 %."))
    # the chunk only mentions "стр.99" — that digit must NOT ground a hallucinated value
    ans = answer_question(QueryRequest(question="Какая пористость?"),
                          _trace_with_chunk("Подробнее см. стр.99 и рис.5."))
    assert ans.grounding_status.value == "insufficient_evidence"


def test_ref_strip_keeps_preposition_values(monkeypatch):  # P2: 'с'/'п' prepositions are not refs
    import app.services.answer.answerer as A
    monkeypatch.setattr(A, "get_gateway", lambda: _FakeGateway("Пористость равна 18 %.", "Пористость равна 18 %."))
    # 'с' here is the preposition "with", 18 is a real value -> must stay grounded (not abstain)
    ans = answer_question(QueryRequest(question="Какая пористость?"), _trace_with_chunk("Пористость с 18 %."))
    assert ans.grounding_status.value != "insufficient_evidence"


def test_extract_decimal_point_value_not_truncated():  # P2 regression
    facts = extract_facts(_doc("Пористость коллектора составляет 18.5 %."), generation_id="g1")
    assert any(f.parameter == "пористость" and f.value == "18.5" for f in facts)


def test_extract_clause_bounds_attribution():  # P2 regression
    facts = extract_facts(_doc("Пористость высокая, а проницаемость составляет 120 мД."), generation_id="g1")
    by = {f.parameter: f.value for f in facts}
    assert by.get("проницаемость") == "120"
    assert by.get("пористость") != "120"   # пористость must NOT grab the proницаемость value


def test_facts_become_citations_with_bbox():
    from app.services.indexing.build import index_parsed_document
    index_parsed_document(_doc("Нефтенасыщенность пласта БС10 составляет 0,72."))
    from app.services.retrieval.retriever import retrieve
    trace = retrieve(QueryRequest(question="Какая нефтенасыщенность пласта БС10?",
                                  filters=QueryFilters()))
    assert trace.facts, "FACTS route found nothing"
    ans = answer_question(QueryRequest(question="Какая нефтенасыщенность пласта БС10?"), trace)
    fact_cites = [c for c in ans.citations if c.citation_id.startswith("fct_")]
    assert fact_cites and fact_cites[0].bbox is not None and fact_cites[0].page_number == 53


def test_fact_answer_fast_path_does_not_call_gateway(monkeypatch):
    import app.services.answer.answerer as A

    def fail_gateway():
        raise AssertionError("gateway should not be called when exact facts are available")

    monkeypatch.setattr(A, "get_gateway", fail_gateway)
    fact = Fact(fact_id="f", parameter="пористость", value="18", raw_value="18",
                unit="проц", doc_id="docF", page_number=53,
                bbox=BBox(x0=1, y0=2, x1=3, y1=4),
                source_text="Пористость коллектора 18 процентов.")
    trace = RetrievalTrace(route="table", facts=[fact], candidates=[])

    ans = answer_question(QueryRequest(question="Какая пористость?", include_trace=True), trace)

    assert ans.grounding_status.value == "grounded"
    assert "пористость" in ans.answer and "18" in ans.answer
    assert ans.egress == "none"
    assert ans.citations[0].bbox is not None
    assert ans.claims[0].citation_ids == ["fct_1"]
