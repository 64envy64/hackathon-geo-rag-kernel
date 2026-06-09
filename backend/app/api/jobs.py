from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas.jobs import Job
from app.store import get_store

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=Job)
def get_job(job_id: str) -> Job:
    job = get_store().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.get("/{job_id}/events")
def get_job_events(job_id: str) -> dict:
    job = get_store().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    # SSE streaming is wired with sse-starlette once the queue is async; for the
    # synchronous skeleton we return the recorded event list.
    return {"job_id": job_id, "stage": job.stage, "events": [e.model_dump() for e in job.events]}
