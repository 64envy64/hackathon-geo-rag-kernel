"""Grounded answerer. Deterministic abstention is enforced HERE, not by the LLM. After
generation, a NUMERIC GATE removes any claim whose number is not backed by a Fact or a cited
chunk, and abstains if nothing grounded remains. Citations (chunk + fact) always carry a local
page+bbox — never the model's output.

Prompt contract (real LLM, task='answer'): evidence fragments are numbered [1..N], facts
first, then chunks. The model returns JSON {answer, claims:[{claim_text, citation_ids:[int]}]}
where citation_ids are 1-based fragment numbers. Mapping back is defensive: out-of-range /
non-integer ids are dropped, empty claims are dropped — a real model's output is never
trusted to be well-formed (the stub's canned object also passes through unchanged)."""
from __future__ import annotations

from app.schemas.answers import (INSUFFICIENT_EVIDENCE_RU, Answer, Citation, Claim)
from app.schemas.common import GroundingStatus
from app.schemas.query import QueryMode, QueryRequest, RetrievalTrace
from app.services.answer.grounding import grounded_numbers, numbers_in, ungrounded_numbers
from app.services.gateway import ChatRequest, Modality, get_gateway
from app.settings import get_settings
from app.store import new_id

GROUNDED_SYSTEM_RU = (
    "Ты — ассистент по геологическим документам. Отвечай ТОЛЬКО по приведённым ниже "
    "фрагментам; они пронумерованы [1..N], сначала идут ФАКТЫ (точные значения), затем "
    "текстовые фрагменты. Числа и значения бери ТОЛЬКО из фрагментов — ничего не выдумывай. "
    "Верни строго JSON вида {\"answer\": \"...\", \"claims\": [{\"claim_text\": \"...\", "
    "\"citation_ids\": [1]}]}: каждое утверждение сопровождай номерами фрагментов-источников "
    "в citation_ids. Если фрагментов недостаточно для ответа — верни ровно "
    "{\"answer\": \"" + INSUFFICIENT_EVIDENCE_RU + "\", \"claims\": []}."
)

_ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "claims": {"type": "array", "items": {"type": "object", "properties": {
            "claim_text": {"type": "string"},
            "citation_ids": {"type": "array", "items": {"type": "integer"}},
        }, "required": ["claim_text", "citation_ids"]}},
    },
    "required": ["answer", "claims"],
}


def _abstain(req: QueryRequest, trace: RetrievalTrace, s, confident: bool = True) -> Answer:
    return Answer(answer_id=new_id("ans"), question=req.question, answer=INSUFFICIENT_EVIDENCE_RU,
                  grounding_status=GroundingStatus.insufficient_evidence, grounding_score=0.0,
                  confidence=1.0 if confident else 0.3, inference_mode=s.inference_mode.value,
                  egress="none", trace=trace if req.include_trace else None)


def _fact_value(f) -> str:
    return " ".join(p for p in [f.raw_value or f.value, f.unit or ""] if p).strip()


def _answer_from_facts(req: QueryRequest, trace: RetrievalTrace, s) -> Answer:
    claims: list[Claim] = []
    citations: list[Citation] = []
    for i, f in enumerate(trace.facts, start=1):
        value = _fact_value(f)
        subject = f" {f.entity}" if f.entity else ""
        claim = f"{f.parameter}{subject}: {value}."
        cid = f"fct_{i}"
        claims.append(Claim(claim_text=claim, citation_ids=[cid], supported=True))
        citations.append(Citation(citation_id=cid, doc_id=f.doc_id, page_number=f.page_number,
                                  quote=f.source_text, bbox=f.bbox,
                                  bboxes=[f.bbox] if f.bbox else []))
    answer = " ".join(c.claim_text for c in claims)
    return Answer(
        answer_id=new_id("ans"), question=req.question, answer=answer, claims=claims,
        citations=citations, grounding_status=GroundingStatus.grounded, grounding_score=1.0,
        confidence=0.95, inference_mode=s.inference_mode.value, egress="none",
        trace=trace if req.include_trace else None,
    )


def _map_citation_ids(raw_ids, n_facts: int, n_chunks: int) -> list[str]:
    """Map model-returned 1-based fragment numbers to citation ids. Fragments [1..n_facts]
    are facts (fct_*), [n_facts+1..n_facts+n_chunks] are chunks (cit_*). Robust to real
    LLM output: non-integers and out-of-range ids are dropped, duplicates collapsed."""
    out: list[str] = []
    for raw in raw_ids or []:
        try:
            k = int(raw)
        except (TypeError, ValueError):
            continue
        if 1 <= k <= n_facts:
            cid = f"fct_{k}"
        elif n_facts < k <= n_facts + n_chunks:
            cid = f"cit_{k - n_facts}"
        else:
            continue  # out-of-range -> dropped, never invented
        if cid not in out:
            out.append(cid)
    return out


def _numeric_fact_citations(claim_text: str, facts: list) -> list[str]:
    claim_nums = numbers_in(claim_text)
    if not claim_nums:
        return []
    out: list[str] = []
    for i, f in enumerate(facts, start=1):
        fact_nums = numbers_in(f.value) | numbers_in(f.raw_value) | numbers_in(f.source_text)
        if claim_nums & fact_nums:
            out.append(f"fct_{i}")
    return out


def _numeric_chunk_citations(claim_text: str, chunks: list) -> list[str]:
    claim_nums = numbers_in(claim_text)
    if not claim_nums:
        return []
    out: list[str] = []
    for i, c in enumerate(chunks, start=1):
        chunk_nums = numbers_in(c.text or c.text_preview)
        if claim_nums <= chunk_nums:
            out.append(f"cit_{i}")
    return out


def _repair_claim_citations(claims: list[Claim], trace: RetrievalTrace) -> list[Claim]:
    """Do not trust the model's citation ids for numeric claims."""
    repaired: list[Claim] = []
    for cl in claims:
        claim_nums = numbers_in(cl.claim_text)
        if claim_nums:
            ids = _numeric_fact_citations(cl.claim_text, trace.facts)
            if not ids:
                ids = _numeric_chunk_citations(cl.claim_text, trace.candidates)
        else:
            ids = list(cl.citation_ids)
        repaired.append(cl.model_copy(update={"citation_ids": ids, "supported": bool(ids)}))
    return repaired


def answer_question(req: QueryRequest, trace: RetrievalTrace) -> Answer:
    s = get_settings()

    # No evidence at all (no chunks AND no facts) -> deterministic refusal, no LLM verdict.
    if not trace.candidates and not trace.facts:
        return _abstain(req, trace, s)

    # Exact FACTS are already local, source-backed, and carry bbox. For numeric factoid/table
    # questions this is both more reliable and much faster than asking a slow local LLM to restate
    # the same value.
    if trace.facts and (not trace.candidates or req.mode == QueryMode.fast):
        return _answer_from_facts(req, trace, s)

    # ── context: numbered fragments, facts FIRST (exact), then chunks ──
    lines: list[str] = []
    for f in trace.facts:
        lines.append(f"[{len(lines) + 1}] ФАКТ [{f.doc_id} стр.{f.page_number}]: "
                     f"{f.parameter} {f.entity} = {f.raw_value} {f.unit or ''}".strip())
    for c in trace.candidates:
        lines.append(f"[{len(lines) + 1}] [{c.doc_id} стр.{c.page_number}] {c.text or c.text_preview}")
    context = "\n".join(lines)

    result, receipt = get_gateway().chat(ChatRequest(
        task="answer",
        messages=[{"role": "system", "content": GROUNDED_SYSTEM_RU},
                  {"role": "user", "content": f"Фрагменты:\n{context}\n\nВопрос: {req.question}\n"
                                              "Ответь на русском, строго в формате JSON."}],
        required_modalities=[Modality.text], require_structured_outputs=True,
        response_schema=_ANSWER_SCHEMA, temperature=0.2,
    ))
    obj = result.obj if isinstance(result.obj, dict) else {}
    answer_text = str(obj.get("answer") or result.text or "").strip()

    n_facts, n_chunks = len(trace.facts), len(trace.candidates)
    claims: list[Claim] = []
    raw_claims = obj.get("claims", [])
    for rc in raw_claims if isinstance(raw_claims, list) else []:
        if not isinstance(rc, dict):
            continue
        claim_text = str(rc.get("claim_text") or "").strip()
        if not claim_text:
            continue   # drop empty claims (real models emit them)
        claims.append(Claim(claim_text=claim_text,
                            citation_ids=_map_citation_ids(rc.get("citation_ids"), n_facts, n_chunks)))

    # The model itself judged the evidence insufficient -> honor the exact abstention copy.
    if not answer_text or answer_text == INSUFFICIENT_EVIDENCE_RU:
        return _abstain(req, trace, s, confident=False)
    if not claims:
        claims = [Claim(claim_text=answer_text, citation_ids=[])]

    # ── NUMERIC GATE (post-generation) ──
    # figure_caption text is a VLM DESCRIPTION of an image, not page text — a number hallucinated
    # by the VLM must never legitimize the same number in the answer. Figures stay citable for
    # descriptive claims but contribute NO numeric evidence.
    grounded = grounded_numbers(trace.facts, [c.text for c in trace.candidates
                                              if c.chunk_type != "figure_caption"])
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

    claims = _repair_claim_citations(claims, trace)
    if not any(cl.citation_ids for cl in claims):
        return _abstain(req, trace, s)

    # ── citations: chunk regions + fact regions (all LOCAL page+bbox) ──
    all_citations = [Citation(citation_id=f"cit_{i+1}", doc_id=c.doc_id, page_number=c.page_number,
                              chunk_id=c.chunk_id, quote=c.text_preview, bbox=c.bbox,
                              bboxes=c.bboxes, chunk_type=c.chunk_type)
                     for i, c in enumerate(trace.candidates)]
    all_citations += [Citation(citation_id=f"fct_{i+1}", doc_id=f.doc_id, page_number=f.page_number,
                               quote=f.source_text, bbox=f.bbox, bboxes=[f.bbox] if f.bbox else [])
                      for i, f in enumerate(trace.facts)]
    used_citation_ids = {cid for cl in claims for cid in cl.citation_ids}
    citations = [c for c in all_citations if c.citation_id in used_citation_ids]

    return Answer(
        answer_id=new_id("ans"), question=req.question, answer=answer_text, claims=claims,
        citations=citations, grounding_status=status, grounding_score=score, confidence=score,
        inference_mode=s.inference_mode.value, egress=receipt.egress_mode,
        route_receipt_id=receipt.receipt_id, trace=trace if req.include_trace else None,
    )
