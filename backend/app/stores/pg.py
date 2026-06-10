"""Postgres-backed stores (SQLAlchemy 2.0 Core + psycopg). One module, four tables:

  documents        — Document metadata; UNIQUE (tenant_id, sha256) = dedup-at-INSERT.
  jobs             — Job tracking (stage/progress/error + events JSONB).
  facts            — FACTS rows, generation-versioned (replace-on-reingest), cross-process
                     visible (worker writes, API reads).
  model_call_audit — RouteReceipt per model call (README compliance contract).

Blobs (uploads / rendered pages) STAY on the local filesystem — same data/uploads scheme as
InMemoryStore, so the bbox-viewer and page endpoints are backend-agnostic.

All classes here are STRICT: construction fails closed with an actionable message when the
server is unreachable. The auto-fallback decision lives in `app.stores.select_store_backend`.
Tables are bootstrapped via metadata.create_all() on first engine use (hackathon MVP — no
migration tool)."""
from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from app.logging_config import get_logger
from app.schemas.documents import Document
from app.schemas.facts import Fact
from app.schemas.jobs import Job
from app.services.gateway.audit import RouteReceipt
from app.stores import _safe_host

log = get_logger("stores.pg")

metadata = sa.MetaData()

documents_t = sa.Table(
    "documents", metadata,
    sa.Column("doc_id", sa.Text, primary_key=True),
    sa.Column("tenant_id", sa.Text, nullable=False, server_default="default"),
    sa.Column("sha256", sa.Text, nullable=False),
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.UniqueConstraint("tenant_id", "sha256", name="uq_documents_tenant_sha"),
)

jobs_t = sa.Table(
    "jobs", metadata,
    sa.Column("job_id", sa.Text, primary_key=True),
    sa.Column("doc_id", sa.Text, nullable=False, index=True),
    sa.Column("stage", sa.Text, nullable=False),
    sa.Column("progress", sa.Float, nullable=False, server_default="0"),
    sa.Column("error", sa.Text, nullable=True),
    sa.Column("events", JSONB, nullable=False, server_default="[]"),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
)

facts_t = sa.Table(
    "facts", metadata,
    sa.Column("fact_id", sa.Text, primary_key=True),
    sa.Column("doc_id", sa.Text, nullable=False, index=True),
    sa.Column("tenant_id", sa.Text, nullable=False, server_default="default"),
    sa.Column("entity", sa.Text, nullable=False, server_default=""),
    sa.Column("parameter", sa.Text, nullable=False),
    sa.Column("unit", sa.Text, nullable=True),
    sa.Column("generation_id", sa.Text, nullable=False, server_default=""),
    sa.Column("confidence", sa.Float, nullable=False, server_default="0"),
    sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Column("payload", JSONB, nullable=False),
)

model_call_audit_t = sa.Table(
    "model_call_audit", metadata,
    sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
    sa.Column("receipt_id", sa.Text, nullable=False, unique=True),
    sa.Column("ts", sa.Text, nullable=False),
    sa.Column("task", sa.Text, nullable=False, server_default=""),
    sa.Column("model_id", sa.Text, nullable=False, server_default=""),
    sa.Column("provider", sa.Text, nullable=False, server_default=""),
    sa.Column("egress_mode", sa.Text, nullable=False, server_default="none"),
    sa.Column("inference_mode", sa.Text, nullable=False, server_default="remote"),
    sa.Column("prompt_sha256", sa.Text, nullable=False, server_default=""),
    sa.Column("in_tokens", sa.Integer, nullable=False, server_default="0"),
    sa.Column("out_tokens", sa.Integer, nullable=False, server_default="0"),
    sa.Column("latency_ms", sa.Integer, nullable=False, server_default="0"),
    sa.Column("stub", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("payload", JSONB, nullable=False),
)

# One engine per DSN, shared by PostgresStore / PostgresFactsStore / PostgresAuditSink so a
# process holds a single pool. create_all() runs once per engine.
_engines: dict[str, sa.Engine] = {}


def get_engine(dsn: str, connect_timeout: int = 2) -> sa.Engine:
    """Shared engine for `dsn`; bootstraps the schema on first use. Fails closed with an
    actionable message when the server is unreachable."""
    eng = _engines.get(dsn)
    if eng is not None:
        return eng
    eng = sa.create_engine(dsn, pool_pre_ping=True,
                           connect_args={"connect_timeout": max(1, connect_timeout)})
    try:
        with eng.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
        metadata.create_all(eng)
    except Exception as exc:
        eng.dispose()
        raise RuntimeError(
            f"Postgres at {_safe_host(dsn)} is unavailable: {exc}. Start it "
            "(docker compose --profile remote up -d postgres) or set STORE_BACKEND=memory."
        ) from exc
    _engines[dsn] = eng
    log.info("postgres_engine_ready", dsn_host=_safe_host(dsn),
             tables=sorted(metadata.tables))
    return eng


def dispose_engines() -> None:
    """Close all pooled connections (app shutdown / test teardown)."""
    for dsn, eng in list(_engines.items()):
        try:
            eng.dispose()
        except Exception as exc:  # noqa: BLE001 — disposal is best-effort
            log.warning("postgres_engine_dispose_failed", dsn_host=_safe_host(dsn), error=str(exc))
        _engines.pop(dsn, None)


def _fact_row(f: Fact) -> dict:
    return {
        "fact_id": f.fact_id, "doc_id": f.doc_id, "tenant_id": f.tenant_id,
        "entity": f.entity or "", "parameter": f.parameter, "unit": f.unit,
        "generation_id": f.generation_id, "confidence": f.confidence,
        "active": True, "payload": f.model_dump(mode="json"),
    }


def _upsert_facts(conn: sa.Connection, facts: list[Fact]) -> int:
    if not facts:
        return 0
    stmt = pg_insert(facts_t)
    stmt = stmt.on_conflict_do_update(
        index_elements=[facts_t.c.fact_id],
        set_={c: stmt.excluded[c] for c in
              ("doc_id", "tenant_id", "entity", "parameter", "unit",
               "generation_id", "confidence", "active", "payload")})
    conn.execute(stmt, [_fact_row(f) for f in facts])
    return len(facts)


class PostgresStore:
    """Drop-in for InMemoryStore (same method surface + `data_dir`). Metadata in Postgres,
    blobs on local fs. Strict: __init__ raises when the server is unreachable."""

    name = "postgres"

    def __init__(self, dsn: str, data_dir: str = "data") -> None:
        self.dsn = dsn
        self.data_dir = Path(data_dir)
        (self.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
        self._engine = get_engine(dsn)

    # documents
    def find_by_sha(self, sha: str, tenant_id: str = "default") -> str | None:
        # tenant-scoped: the unique constraint is (tenant_id, sha256) — a cross-tenant match
        # must NOT dedup (that would leak one tenant's document into another).
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.select(documents_t.c.doc_id)
                .where(documents_t.c.sha256 == sha, documents_t.c.tenant_id == tenant_id)
                .order_by(documents_t.c.created_at).limit(1)).first()
            return row[0] if row else None

    def save_document(self, doc: Document) -> None:
        stmt = pg_insert(documents_t).values(
            doc_id=doc.doc_id, tenant_id=doc.tenant_id, sha256=doc.sha256,
            status=doc.status.value, payload=doc.model_dump(mode="json"))
        stmt = stmt.on_conflict_do_update(
            index_elements=[documents_t.c.doc_id],
            set_={"tenant_id": stmt.excluded.tenant_id, "sha256": stmt.excluded.sha256,
                  "status": stmt.excluded.status, "payload": stmt.excluded.payload,
                  "updated_at": sa.func.now()})
        try:
            with self._engine.begin() as conn:
                conn.execute(stmt)
        except IntegrityError as exc:
            # UNIQUE (tenant_id, sha256) race: same content inserted concurrently. RAISE instead
            # of silently dropping the row — otherwise the caller keeps a doc_id that was never
            # persisted (phantom doc: jobs/chunks reference a document that does not exist).
            existing = self.find_by_sha(doc.sha256, doc.tenant_id)
            log.error("document_duplicate_content_race", doc_id=doc.doc_id,
                      existing_doc_id=existing, sha256=doc.sha256[:12])
            raise RuntimeError(
                f"duplicate content: doc {existing} already stores sha {doc.sha256[:12]}…  "
                f"(re-upload race) — use the existing doc_id") from exc

    def get_document(self, doc_id: str) -> Document | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(documents_t.c.payload)
                               .where(documents_t.c.doc_id == doc_id)).first()
            return Document.model_validate(row[0]) if row else None

    def list_documents(self) -> list[Document]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.select(documents_t.c.payload)
                                .order_by(documents_t.c.created_at)).all()
            return [Document.model_validate(r[0]) for r in rows]

    def save_blob(self, doc_id: str, filename: str, data: bytes) -> str:
        path = self.data_dir / "uploads" / f"{doc_id}_{filename}"
        path.write_bytes(data)
        return f"file://{path.resolve()}"

    # jobs
    def save_job(self, job: Job) -> None:
        stmt = pg_insert(jobs_t).values(
            job_id=job.job_id, doc_id=job.doc_id, stage=job.stage.value,
            progress=job.progress, error=job.error,
            events=[e.model_dump(mode="json") for e in job.events],
            payload=job.model_dump(mode="json"))
        stmt = stmt.on_conflict_do_update(
            index_elements=[jobs_t.c.job_id],
            set_={"stage": stmt.excluded.stage, "progress": stmt.excluded.progress,
                  "error": stmt.excluded.error, "events": stmt.excluded.events,
                  "payload": stmt.excluded.payload, "updated_at": sa.func.now()})
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def get_job(self, job_id: str) -> Job | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(jobs_t.c.payload)
                               .where(jobs_t.c.job_id == job_id)).first()
            return Job.model_validate(row[0]) if row else None

    # facts (same `facts` table the PostgresFactsStore serves)
    def add_facts(self, facts: list[Fact]) -> None:
        with self._engine.begin() as conn:
            _upsert_facts(conn, facts)

    def close(self) -> None:
        eng = _engines.pop(self.dsn, None)
        if eng is not None:
            eng.dispose()


class PostgresFactsStore:
    """FactsStoreProtocol on the shared `facts` table — facts written by the worker process
    are visible to the API process (the whole point vs the in-memory store)."""

    name = "postgres-facts"

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._engine = get_engine(dsn)

    def upsert(self, facts: list[Fact]) -> int:
        with self._engine.begin() as conn:
            return _upsert_facts(conn, facts)

    def deactivate_document_except(self, doc_id: str, keep_generation: str) -> int:
        stmt = (sa.update(facts_t)
                .where(facts_t.c.doc_id == doc_id, facts_t.c.active.is_(True),
                       facts_t.c.generation_id != keep_generation)
                .values(active=False))
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount or 0

    def count(self, only_active: bool = True) -> int:
        stmt = sa.select(sa.func.count()).select_from(facts_t)
        if only_active:
            stmt = stmt.where(facts_t.c.active.is_(True))
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar_one())

    def lookup(self, parameter: str | None = None, entity: str | None = None,
               unit: str | None = None, doc_ids: list[str] | None = None,
               tenant_id: str = "default", limit: int = 10) -> list[Fact]:
        stmt = (sa.select(facts_t.c.payload)
                .where(facts_t.c.active.is_(True), facts_t.c.tenant_id == tenant_id))
        if doc_ids:
            stmt = stmt.where(facts_t.c.doc_id.in_(doc_ids))
        else:
            # Unfiltered queries should not surface orphan/stale facts from old demo runs whose
            # document metadata no longer exists. Explicit doc_ids remain exact and testable.
            stmt = stmt.select_from(
                facts_t.join(documents_t, sa.and_(
                    documents_t.c.doc_id == facts_t.c.doc_id,
                    documents_t.c.tenant_id == facts_t.c.tenant_id,
                    documents_t.c.status == "indexed",
                ))
            )
        if parameter:
            stmt = stmt.where(facts_t.c.parameter.ilike(f"%{parameter}%"))
        if entity:
            stmt = stmt.where(facts_t.c.entity.ilike(f"%{entity}%"))
        if unit:
            stmt = stmt.where(facts_t.c.unit == unit)
        # same ordering contract as InMemoryFactsStore: -confidence, deterministic tiebreak
        stmt = stmt.order_by(facts_t.c.confidence.desc(), facts_t.c.fact_id).limit(limit)
        with self._engine.connect() as conn:
            return [Fact.model_validate(r[0]) for r in conn.execute(stmt).all()]


class PostgresAuditSink:
    """AuditSink on the `model_call_audit` table (README compliance contract). RouteReceipt
    schema is stored verbatim in `payload`; hot columns are split out for SQL filtering."""

    name = "postgres-audit"

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._engine = get_engine(dsn)

    def record(self, receipt: RouteReceipt) -> None:
        stmt = pg_insert(model_call_audit_t).values(
            receipt_id=receipt.receipt_id, ts=receipt.ts, task=receipt.task,
            model_id=receipt.model_id, provider=receipt.provider,
            egress_mode=receipt.egress_mode, inference_mode=receipt.inference_mode,
            prompt_sha256=receipt.prompt_sha256, in_tokens=receipt.in_tokens,
            out_tokens=receipt.out_tokens, latency_ms=receipt.latency_ms,
            stub=receipt.stub, payload=receipt.model_dump(mode="json"),
        ).on_conflict_do_nothing(index_elements=[model_call_audit_t.c.receipt_id])
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def recent(self, limit: int = 50) -> list[RouteReceipt]:
        stmt = (sa.select(model_call_audit_t.c.payload)
                .order_by(model_call_audit_t.c.id.desc()).limit(limit))
        with self._engine.connect() as conn:
            return [RouteReceipt.model_validate(r[0]) for r in conn.execute(stmt).all()]
