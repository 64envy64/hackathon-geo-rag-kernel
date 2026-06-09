"""Grounded answerer. Deterministic abstention is enforced HERE, not by the LLM. After
generation, a NUMERIC GATE removes any claim whose number is not backed by a Fact or a cited
chunk, and abstains if nothing grounded remains. Citations (chunk + fact) always carry a local
page+bbox — never the model's output."""
from __future__ import annotations

from app.schemas.answers import (INSUFFICIENT_EVIDENCE_RU, Answer, Citation, Claim)
from app.schemas.common import GroundingStatus
from app.schemas.query import QueryRequest, RetrievalTrace
from app.services.answer.grounding import grounded_numbers, ungrounded_numbers
from app.services.gateway import ChatRequest, Modality, get_gateway
from app.settings import get_settings
from app.store import new_id

GROUNDED_SYSTEM_RU = (
    "Ты отвечаешь СТРОГО по предоставленному контексту (фрагменты и факты). После каждого факта "
    "ставь [doc:стр.N]. Числа бери ТОЛЬКО из контекста. Если данных нет — верни ровно: «"
    + INSUFFICIENT_EVIDENCE_RU + "». Не выдумывай."
)

_ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "claims": {"type": "array", "items": {"type": "object", "properties": {
            "claim_text": {"type": "string"},
            "citation_ids": {"type": "array", "items": {"type": "string"}},
        }, "required": ["claim_text", "citation_ids"]}},
    },
    "required": ["answer", "claims"],
}


def _abstain(req: QueryRequest, trace: RetrievalTrace, s, confident: bool = True) -> Answer:
    return Answer(answer_id=new_id("ans"), question=req.question, answer=INSUFFICIENT_EVIDENCE_RU,
                  grounding_status=GroundingStatus.insufficient_evidence, grounding_score=0.0,
                  confidence=1.0 if confident else 0.3, inference_mode=s.inference_mode.value,
                  egress="none", trace=trace if req.include_trace else None)


def answer_question(req: QueryRequest, trace: RetrievalTrace) -> Answer:
    s = get_settings()

    # No evidence at all (no chunks AND no facts) -> deterministic refusal, no LLM verdict.
    if not trace.candidates and not trace.facts:
        return _abstain(req, trace, s)

    # ── context: facts FIRST (exact), then chunks ──
    fact_lines = [f"[{f.doc_id} стр.{f.page_number}] ФАКТ: {f.parameter} {f.entity} = "
                  f"{f.raw_value} {f.unit or ''}".strip() for f in trace.facts]
    chunk_lines = [f"[{c.doc_id} стр.{c.page_number}] {c.text or c.text_preview}" for c in trace.candidates]
    context = "\n".join(fact_lines + chunk_lines)

    result, receipt = get_gateway().chat(ChatRequest(
        task="answer",
        messages=[{"role": "system", "content": GROUNDED_SYSTEM_RU},
                  {"role": "user", "content": f"Контекст:\n{context}\n\nВопрос: {req.question}"}],
        required_modalities=[Modality.text], require_structured_outputs=True,
        response_schema=_ANSWER_SCHEMA, temperature=0.2,
    ))
    obj = result.obj or {}
    answer_text = obj.get("answer", result.text)
    claims = [Claim(claim_text=c.get("claim_text", ""), citation_ids=c.get("citation_ids", []))
              for c in obj.get("claims", [])]

    # ── NUMERIC GATE (post-generation) ──
    grounded = grounded_numbers(trace.facts, [c.text for c in trace.candidates])
    if ungrounded_numbers(answer_text, grounded):
        kept = [cl for cl in claims if not ungrounded_numbers(cl.claim_text, grounded)]
        rebuilt = " ".join(cl.claim_text for cl in kept).strip()
        # abstain if nothing salvageable or the rebuilt answer still has an ungrounded number
        if not kept or ungrounded_numbers(rebuilt, grounded):
            return _abstain(req, trace, s)
        answer_text, claims = rebuilt, kept
        status, score = GroundingStatus.partially_grounded, 0.4
    else:
        status, score = GroundingStatus.partially_grounded, 0.6

    # ── citations: chunk regions + fact regions (all LOCAL page+bbox) ──
    citations = [Citation(citation_id=f"cit_{i+1}", doc_id=c.doc_id, page_number=c.page_number,
                          chunk_id=c.chunk_id, quote=c.text_preview, bbox=c.bbox, bboxes=c.bboxes)
                 for i, c in enumerate(trace.candidates)]
    citations += [Citation(citation_id=f"fct_{i+1}", doc_id=f.doc_id, page_number=f.page_number,
                           quote=f.source_text, bbox=f.bbox, bboxes=[f.bbox] if f.bbox else [])
                  for i, f in enumerate(trace.facts)]

    return Answer(
        answer_id=new_id("ans"), question=req.question, answer=answer_text, claims=claims,
        citations=citations, grounding_status=status, grounding_score=score, confidence=score,
        inference_mode=s.inference_mode.value, egress=receipt.egress_mode,
        route_receipt_id=receipt.receipt_id, trace=trace if req.include_trace else None,
    )
