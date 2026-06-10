"""Document/job/facts store + local-fs blob storage, behind one method surface.

Backends (selected by STORE_BACKEND, see app.stores.select_store_backend):
  memory   — in-process dicts (offline skeleton / tests).
  postgres — app.stores.pg.PostgresStore (SQLAlchemy 2.0 + psycopg); blobs stay on local fs.
  auto     — postgres when POSTGRES_DSN is set AND reachable, else memory with a LOUD warning.
"""
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

from app.schemas.documents import Document
from app.schemas.facts import Fact
from app.schemas.jobs import Job


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class InMemoryStore:
    def __init__(self, data_dir: str = "data") -> None:
        self.data_dir = Path(data_dir)
        (self.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
        self.documents: dict[str, Document] = {}
        self.jobs: dict[str, Job] = {}
        self.facts: list[Fact] = []
        self._sha_index: dict[str, str] = {}  # sha256 -> doc_id (dedup)

    # documents
    def find_by_sha(self, sha: str, tenant_id: str = "default") -> str | None:
        doc_id = self._sha_index.get(sha)
        if doc_id is None:
            return None
        doc = self.documents.get(doc_id)
        return doc_id if (doc is None or doc.tenant_id == tenant_id) else None

    def save_document(self, doc: Document) -> None:
        self.documents[doc.doc_id] = doc
        self._sha_index[doc.sha256] = doc.doc_id

    def get_document(self, doc_id: str) -> Document | None:
        return self.documents.get(doc_id)

    def list_documents(self) -> list[Document]:
        return list(self.documents.values())

    def save_blob(self, doc_id: str, filename: str, data: bytes) -> str:
        path = self.data_dir / "uploads" / f"{doc_id}_{filename}"
        path.write_bytes(data)
        return f"file://{path.resolve()}"

    # jobs
    def save_job(self, job: Job) -> None:
        self.jobs[job.job_id] = job

    def get_job(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    # facts
    def add_facts(self, facts: list[Fact]) -> None:
        self.facts.extend(facts)


_store = None  # InMemoryStore | app.stores.pg.PostgresStore


def get_store():
    """Global singleton. Selection is fail-closed for STORE_BACKEND=postgres; 'auto' falls
    back to memory only WITH a logged warning (inside select_store_backend)."""
    global _store
    if _store is None:
        from app.settings import get_settings
        from app.stores import select_store_backend
        s = get_settings()
        if select_store_backend(s) == "postgres":
            from app.stores.pg import PostgresStore  # lazy: needs the 'stores' extra
            _store = PostgresStore(s.postgres_dsn, s.resolved_data_dir)
        else:
            _store = InMemoryStore(s.resolved_data_dir)
    return _store


def reset_store() -> None:
    """Drop the singleton (tests). Does NOT dispose shared engines — see close_store()."""
    global _store
    _store = None


def close_store() -> None:
    """App shutdown: close backend handles (Postgres pool), then drop the singleton."""
    global _store
    if _store is not None and hasattr(_store, "close"):
        _store.close()
    _store = None
