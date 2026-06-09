from __future__ import annotations

from fastapi import APIRouter

from app.services.gateway import get_audit_sink

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("/model-calls")
def model_calls(limit: int = 50) -> dict:
    """Route receipts — the auditable record of every model call (compliance proof)."""
    receipts = get_audit_sink().recent(limit)
    return {"count": len(receipts), "receipts": [r.model_dump() for r in receipts]}
