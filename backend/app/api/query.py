from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.security import require_api_key
from app.schemas.answers import Answer
from app.schemas.query import QueryRequest, RetrievalTrace
from app.services.answer.answerer import answer_question
from app.services.gateway import PolicyError
from app.services.retrieval.retriever import retrieve

router = APIRouter(prefix="/query", tags=["query"])


@router.post("/retrieve", response_model=RetrievalTrace, dependencies=[Depends(require_api_key)])
def query_retrieve(req: QueryRequest) -> RetrievalTrace:
    return retrieve(req)


@router.post("", response_model=Answer, dependencies=[Depends(require_api_key)])
def query(req: QueryRequest) -> Answer:
    trace = retrieve(req)
    try:
        return answer_question(req, trace)
    except PolicyError as exc:
        # fail-closed routing surfaced honestly, not silently downgraded
        from app.schemas.answers import INSUFFICIENT_EVIDENCE_RU
        from app.schemas.common import GroundingStatus
        from app.store import new_id
        return Answer(
            answer_id=new_id("ans"),
            question=req.question,
            answer=f"{INSUFFICIENT_EVIDENCE_RU} (gateway policy: {exc})",
            grounding_status=GroundingStatus.insufficient_evidence,
            trace=trace if req.include_trace else None,
        )
