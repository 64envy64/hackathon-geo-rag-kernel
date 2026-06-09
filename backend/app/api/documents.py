from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.core.security import require_api_key
from app.schemas.documents import Document, DocStatus, UploadResponse
from app.schemas.jobs import Job, JobStage
from app.services.ingest import render
from app.services.ingest.pipeline import run_ingestion
from app.settings import get_settings
from app.store import get_store, new_id, sha256_bytes
from app.workers.job_queue import get_job_queue

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("", response_model=UploadResponse, dependencies=[Depends(require_api_key)])
async def upload_document(file: UploadFile = File(...)) -> UploadResponse:
    store = get_store()
    data = await file.read()
    sha = sha256_bytes(data)

    existing = store.find_by_sha(sha)
    if existing:
        doc = store.get_document(existing)
        assert doc is not None
        return UploadResponse(doc_id=doc.doc_id, job_id="dedup", status=doc.status, deduplicated=True)

    doc_id = new_id("doc")
    uri = store.save_blob(doc_id, file.filename or "upload.bin", data)
    pdf_path = uri.replace("file://", "")
    doc = Document(
        doc_id=doc_id,
        filename=file.filename or "upload.bin",
        storage_uri=uri,
        mime_type=file.content_type or mimetypes.guess_type(file.filename or "")[0] or "application/octet-stream",
        file_size_bytes=len(data),
        sha256=sha,
        page_count=render.page_count(pdf_path),
        status=DocStatus.processing,
    )
    store.save_document(doc)

    job = Job(job_id=new_id("job"), doc_id=doc_id, stage=JobStage.queued)
    store.save_job(job)

    # Broker-serializable payload — no live objects cross the queue boundary.
    payload = {
        "job_id": job.job_id,
        "doc_id": doc_id,
        "pdf_path": pdf_path,
        "out_dir": str(store.data_dir / "rendered" / doc_id),
        "fast": get_settings().fast_ingestion_mode,
    }
    get_job_queue().enqueue(run_ingestion, payload)

    # Async ingestion: status is processing until the job reports done (poll /jobs/{id}).
    return UploadResponse(doc_id=doc_id, job_id=job.job_id, status=DocStatus.processing)


@router.get("", response_model=list[Document])
def list_documents() -> list[Document]:
    return get_store().list_documents()


@router.get("/{doc_id}", response_model=Document | None)
def get_document(doc_id: str) -> Document | None:
    return get_store().get_document(doc_id)


def _page_png(store, doc_id: str, page_number: int) -> Path:
    # rendered by the pipeline at data/rendered/{doc_id}/page_{n:04d}.png (1-indexed PDF page)
    return store.data_dir / "rendered" / doc_id / f"page_{page_number:04d}.png"


@router.get("/{doc_id}/pages/{page_number}/image")
def get_page_image(doc_id: str, page_number: int):
    """Serve the rendered page PNG — the LOCAL substrate the bbox-viewer highlights."""
    store = get_store()
    if store.get_document(doc_id) is None:
        raise HTTPException(status_code=404, detail="document not found")
    p = _page_png(store, doc_id, page_number)
    if not p.exists():
        raise HTTPException(status_code=404, detail="page image not rendered (raise RENDER_MAX_PAGES?)")
    return FileResponse(str(p), media_type="image/png",
                        headers={"Cache-Control": "public, max-age=3600"})


@router.get("/{doc_id}/pages/{page_number}")
def get_page_meta(doc_id: str, page_number: int) -> dict:
    """Page metadata for the viewer: image URL + natural size (bbox coords are in this space)."""
    store = get_store()
    if store.get_document(doc_id) is None:
        raise HTTPException(status_code=404, detail="document not found")
    p = _page_png(store, doc_id, page_number)
    width = height = 0
    if p.exists():
        try:
            from PIL import Image  # type: ignore
            with Image.open(p) as im:
                width, height = im.size
        except Exception:  # noqa: BLE001 — dims are best-effort; the browser also has naturalWidth
            pass
    return {
        "doc_id": doc_id, "page_number": page_number,
        "image_url": f"/documents/{doc_id}/pages/{page_number}/image",
        "rendered": p.exists(), "width": width, "height": height,
    }
