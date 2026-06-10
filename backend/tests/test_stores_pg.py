"""Persisted-store tests.

Two layers:
  1. Backend SELECTION (offline, always runs): auto/memory/postgres resolution is fail-closed
     for strict mode and falls back loudly in auto mode.
  2. LIVE Postgres round-trips (documents dedup-at-INSERT, jobs, facts, model_call_audit):
     skip cleanly when Postgres at localhost:5432 is down (offline laptop / CI).

The live DSN is the compose-published dev server and is intentionally HARDCODED here —
tests must not assert against .env."""
from __future__ import annotations

import uuid

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("psycopg")

PG_TEST_DSN = "postgresql+psycopg://kernel:kernel@localhost:5432/kernel"


def _pg_up() -> bool:
    from app.stores import probe_postgres
    return probe_postgres(PG_TEST_DSN, timeout=2.0)


requires_pg = pytest.mark.skipif(not _pg_up(), reason=f"Postgres not reachable at {PG_TEST_DSN}")


# ── selection (offline) ──────────────────────────────────────────────────────

@pytest.fixture()
def _isolated(monkeypatch):
    """Reset every selection singleton around each test."""
    from app.services.facts.store import reset_facts_store
    from app.services.gateway.audit import reset_audit_sink
    from app.settings import reset_settings
    from app.store import reset_store

    def _reset():
        reset_settings()
        reset_store()
        reset_facts_store()
        reset_audit_sink()

    _reset()
    yield monkeypatch
    _reset()


def test_explicit_memory_backend_everywhere(_isolated):
    _isolated.setenv("STORE_BACKEND", "memory")
    from app.services.facts.store import InMemoryFactsStore, get_facts_store
    from app.services.gateway.audit import InMemoryAuditSink, get_audit_sink
    from app.store import InMemoryStore, get_store
    assert isinstance(get_store(), InMemoryStore)
    assert isinstance(get_facts_store(), InMemoryFactsStore)
    assert isinstance(get_audit_sink(), InMemoryAuditSink)


def test_auto_without_dsn_selects_memory(_isolated):
    _isolated.setenv("STORE_BACKEND", "auto")
    _isolated.setenv("POSTGRES_DSN", "")
    from app.store import InMemoryStore, get_store
    assert isinstance(get_store(), InMemoryStore)


def test_strict_postgres_without_dsn_fails_closed(_isolated):
    _isolated.setenv("STORE_BACKEND", "postgres")
    _isolated.setenv("POSTGRES_DSN", "")
    from app.store import get_store
    with pytest.raises(RuntimeError, match="POSTGRES_DSN"):
        get_store()


def test_strict_postgres_unreachable_fails_closed_with_actionable_error(_isolated):
    _isolated.setenv("STORE_BACKEND", "postgres")
    # closed port -> immediate connection refused (no live server needed)
    _isolated.setenv("POSTGRES_DSN", "postgresql+psycopg://kernel:kernel@localhost:59999/kernel")
    from app.store import get_store
    with pytest.raises(RuntimeError, match="unavailable"):
        get_store()


def test_unknown_backend_rejected(_isolated):
    _isolated.setenv("STORE_BACKEND", "sqlite")
    from app.store import get_store
    with pytest.raises(RuntimeError, match="STORE_BACKEND"):
        get_store()


# ── live Postgres round-trips (skipped offline) ──────────────────────────────

def _delete(table, col, values) -> None:
    import sqlalchemy as sa
    from app.stores.pg import get_engine
    with get_engine(PG_TEST_DSN).begin() as conn:
        conn.execute(sa.delete(table).where(col.in_(values)))


def _doc(sha: str, filename: str = "a.pdf"):
    from app.schemas.documents import Document
    return Document(doc_id=f"doc_{uuid.uuid4().hex[:12]}", filename=filename,
                    storage_uri="file:///tmp/x", mime_type="application/pdf",
                    file_size_bytes=3, sha256=sha)


@requires_pg
def test_pg_documents_roundtrip_and_dedup_at_insert(tmp_path):
    from app.stores.pg import PostgresStore, documents_t
    store = PostgresStore(PG_TEST_DSN, data_dir=str(tmp_path))
    sha = uuid.uuid4().hex
    d1, d2 = _doc(sha), _doc(sha, filename="copy.pdf")
    try:
        store.save_document(d1)
        assert store.find_by_sha(sha) == d1.doc_id
        got = store.get_document(d1.doc_id)
        assert got is not None and got.filename == "a.pdf" and got.sha256 == sha
        assert d1.doc_id in [d.doc_id for d in store.list_documents()]

        # dedup-at-INSERT: same (tenant_id, sha256) under a NEW doc_id is rejected by the unique
        # constraint — and the caller is TOLD (raise), never left holding a phantom doc_id whose
        # row was silently dropped (audit #10). The existing document wins, no duplicate appears.
        import pytest
        with pytest.raises(RuntimeError, match="duplicate content"):
            store.save_document(d2)
        assert store.get_document(d2.doc_id) is None
        assert store.find_by_sha(sha) == d1.doc_id

        # update path (same doc_id) still works
        d1.status = d1.status.__class__.indexed
        store.save_document(d1)
        assert store.get_document(d1.doc_id).status.value == "indexed"

        # blobs stay on the local fs
        uri = store.save_blob(d1.doc_id, "a.pdf", b"PDF")
        assert uri.startswith("file://") and (tmp_path / "uploads").exists()
    finally:
        _delete(documents_t, documents_t.c.doc_id, [d1.doc_id, d2.doc_id])


@requires_pg
def test_pg_jobs_roundtrip_with_events(tmp_path):
    from app.schemas.jobs import Job, JobEvent, JobStage
    from app.stores.pg import PostgresStore, jobs_t
    store = PostgresStore(PG_TEST_DSN, data_dir=str(tmp_path))
    job = Job(job_id=f"job_{uuid.uuid4().hex[:12]}", doc_id="doc_x")
    try:
        store.save_job(job)
        job.stage = JobStage.render
        job.progress = 0.15
        job.events.append(JobEvent(stage=JobStage.render, progress=0.15, message="rendered 3 стр."))
        store.save_job(job)

        # a SECOND store instance must see it (cross-process contract)
        store2 = PostgresStore(PG_TEST_DSN, data_dir=str(tmp_path))
        got = store2.get_job(job.job_id)
        assert got is not None and got.stage == JobStage.render
        assert got.events and got.events[0].message == "rendered 3 стр."
        assert store2.get_job("job_missing") is None
    finally:
        _delete(jobs_t, jobs_t.c.job_id, [job.job_id])


def _fact(doc_id: str, generation: str, parameter: str = "пористость", entity: str = "пласт БС10",
          unit: str | None = "%", confidence: float = 0.9, tenant: str = "default"):
    from app.schemas.facts import Fact
    return Fact(fact_id=f"fact_{uuid.uuid4().hex[:12]}", entity=entity, parameter=parameter,
                value="18", raw_value="18", unit=unit, doc_id=doc_id, tenant_id=tenant,
                page_number=5, confidence=confidence, source_text="пористость 18 %",
                generation_id=generation)


@requires_pg
def test_pg_facts_lookup_filters_ordering_and_generation_replacement():
    from app.stores.pg import PostgresFactsStore, facts_t
    fs = PostgresFactsStore(PG_TEST_DSN)
    doc_id = f"doc_{uuid.uuid4().hex[:12]}"
    old = _fact(doc_id, "gen-old", confidence=0.5)
    keep_hi = _fact(doc_id, "gen-new", confidence=0.95)
    keep_lo = _fact(doc_id, "gen-new", confidence=0.6)
    other_param = _fact(doc_id, "gen-new", parameter="глубина", unit="м")
    ids = [f.fact_id for f in (old, keep_hi, keep_lo, other_param)]
    try:
        assert fs.upsert([old, keep_hi, keep_lo, other_param]) == 4
        # replace-on-reingest: everything outside gen-new flips inactive
        assert fs.deactivate_document_except(doc_id, "gen-new") == 1
        assert fs.count(only_active=False) >= 4

        hits = fs.lookup(parameter="пористость", doc_ids=[doc_id])
        assert [f.fact_id for f in hits] == [keep_hi.fact_id, keep_lo.fact_id]  # -confidence
        assert all(f.generation_id == "gen-new" for f in hits)

        assert fs.lookup(parameter="глубина", doc_ids=[doc_id])[0].unit == "м"
        assert fs.lookup(entity="БС10", doc_ids=[doc_id], unit="%")
        assert fs.lookup(doc_ids=[doc_id], tenant_id="other-tenant") == []
        assert fs.lookup(doc_ids=["doc_nonexistent"]) == []

        # idempotent upsert reactivates + replaces by fact_id (no duplicates)
        assert fs.upsert([keep_hi]) == 1
        assert [f.fact_id for f in fs.lookup(parameter="пористость", doc_ids=[doc_id], limit=10)] \
            == [keep_hi.fact_id, keep_lo.fact_id]
    finally:
        _delete(facts_t, facts_t.c.fact_id, ids)


@requires_pg
def test_pg_audit_sink_records_route_receipts_newest_first():
    from app.services.gateway.audit import RouteReceipt
    from app.stores.pg import PostgresAuditSink, model_call_audit_t
    sink = PostgresAuditSink(PG_TEST_DSN)
    r1 = RouteReceipt(receipt_id=f"rcpt_{uuid.uuid4().hex[:12]}", ts="2026-06-09T00:00:00Z",
                      task="answer", model_id="qwen3:4b", provider="vllm", egress_mode="local",
                      inference_mode="local", prompt_sha256="ab" * 32, in_tokens=10,
                      out_tokens=20, latency_ms=150, stub=False)
    r2 = r1.model_copy(update={"receipt_id": f"rcpt_{uuid.uuid4().hex[:12]}", "task": "extract"})
    try:
        sink.record(r1)
        sink.record(r2)
        sink.record(r2)  # idempotent on receipt_id — no duplicate row
        recent = sink.recent(limit=1000)
        ours = [r for r in recent if r.receipt_id in (r1.receipt_id, r2.receipt_id)]
        assert [r.receipt_id for r in ours] == [r2.receipt_id, r1.receipt_id]  # newest first
        assert ours[1].model_id == "qwen3:4b" and ours[1].latency_ms == 150
    finally:
        _delete(model_call_audit_t, model_call_audit_t.c.receipt_id,
                [r1.receipt_id, r2.receipt_id])
