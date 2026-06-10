"""Citation-id mapping robustness in the answerer: a REAL LLM returns integer fragment
numbers [1..N] (facts first, then chunks) — the mapping back to fct_*/cit_* citation ids must
clamp out-of-range ids, skip garbage, and drop empty claims. Offline: gateway is faked."""
from __future__ import annotations

from app.schemas.common import BBox
from app.schemas.facts import Fact
from app.schemas.query import QueryRequest, RetrievalTrace, RetrievedChunk
from app.services.answer.answerer import _map_citation_ids, answer_question


class _FakeResult:
    def __init__(self, obj):
        self.obj = obj
        self.text = obj.get("answer", "") if isinstance(obj, dict) else ""


class _FakeReceipt:
    receipt_id = "rcpt_fake"
    egress_mode = "local"


class _FakeGateway:
    def __init__(self, obj):
        self._obj = obj
        self.requests = []

    def chat(self, req):
        self.requests.append(req)
        return _FakeResult(self._obj), _FakeReceipt()


def _trace() -> RetrievalTrace:
    fact = Fact(fact_id="f1", parameter="пористость", value="18", raw_value="18", unit="%",
                doc_id="docF", page_number=53, bbox=BBox(x0=1, y0=2, x1=3, y1=4))
    chunks = [
        RetrievedChunk(chunk_id="c1", doc_id="docF", page_number=53, score=1.0,
                       text="Пористость коллектора 18 %."),
        RetrievedChunk(chunk_id="c2", doc_id="docF", page_number=54, score=0.9,
                       text="Описание разреза."),
    ]
    return RetrievalTrace(route="table", facts=[fact], candidates=chunks)


def test_map_citation_ids_facts_first_then_chunks():
    # 1 fact + 2 chunks: [1]=fct_1, [2]=cit_1, [3]=cit_2
    assert _map_citation_ids([1, 2, 3], 1, 2) == ["fct_1", "cit_1", "cit_2"]


def test_map_citation_ids_clamps_and_skips_garbage():
    assert _map_citation_ids([0, -1, 99, "2", "abc", None, 2], 1, 2) == ["cit_1"]
    assert _map_citation_ids(None, 1, 2) == []
    assert _map_citation_ids([], 0, 0) == []


def test_answerer_maps_real_llm_citation_ids(monkeypatch):
    import app.services.answer.answerer as A
    gw = _FakeGateway({
        "answer": "Пористость коллектора составляет 18 %.",
        "claims": [
            {"claim_text": "Пористость 18 %.", "citation_ids": [1, 2]},   # fact + chunk 1
            {"claim_text": "", "citation_ids": [1]},                       # empty -> dropped
            {"claim_text": "Разрез описан.", "citation_ids": [3, 42]},     # 42 out of range
        ],
    })
    monkeypatch.setattr(A, "get_gateway", lambda: gw)
    ans = answer_question(QueryRequest(question="Какая пористость?"), _trace())
    assert ans.grounding_status.value != "insufficient_evidence"
    assert len(ans.claims) == 2
    assert ans.claims[0].citation_ids == ["fct_1", "cit_1"]
    assert ans.claims[1].citation_ids == ["cit_2"]   # 42 dropped, never invented
    # the cited ids actually exist among the answer's citations
    all_ids = {c.citation_id for c in ans.citations}
    for cl in ans.claims:
        assert set(cl.citation_ids) <= all_ids


def test_answerer_prompt_numbers_fragments_facts_first(monkeypatch):
    import app.services.answer.answerer as A
    gw = _FakeGateway({"answer": "Пористость 18 %.", "claims": []})
    monkeypatch.setattr(A, "get_gateway", lambda: gw)
    answer_question(QueryRequest(question="Какая пористость?"), _trace())
    user_msg = gw.requests[0].messages[-1]["content"]
    assert "[1] ФАКТ" in user_msg          # facts numbered first
    assert "[2]" in user_msg and "[3]" in user_msg
    system_msg = gw.requests[0].messages[0]["content"]
    assert "ТОЛЬКО" in system_msg          # отвечать только по фрагментам
    assert "Недостаточно информации в предоставленных источниках." in system_msg


def test_answerer_honors_model_abstention_copy(monkeypatch):
    import app.services.answer.answerer as A
    gw = _FakeGateway({"answer": "Недостаточно информации в предоставленных источниках.",
                       "claims": []})
    monkeypatch.setattr(A, "get_gateway", lambda: gw)
    ans = answer_question(QueryRequest(question="Какой дебит скважины 999?"), _trace())
    assert ans.grounding_status.value == "insufficient_evidence"
    assert ans.answer == "Недостаточно информации в предоставленных источниках."


def test_answerer_tolerates_malformed_llm_object(monkeypatch):
    import app.services.answer.answerer as A
    # claims is not a list, answer missing -> falls back to text; no crash
    gw = _FakeGateway({"claims": {"oops": 1}})
    monkeypatch.setattr(A, "get_gateway", lambda: gw)
    ans = answer_question(QueryRequest(question="Какая пористость?"), _trace())
    # empty answer text -> deterministic abstention (low confidence), never a crash
    assert ans.grounding_status.value == "insufficient_evidence"
