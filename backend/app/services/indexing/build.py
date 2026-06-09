"""ParsedDocument -> chunks + FACTS -> embeddings -> stores. Engine-agnostic.

ONE generation_id per ingest drives replace-on-reingest for BOTH the chunk index and the
FACTS store, so stale chunks AND stale numeric facts are retired together. `index_version`
stays a caller-controlled semantic stamp; activation always keys on the unique generation."""
from __future__ import annotations

import uuid

from app.logging_config import get_logger
from app.schemas.parsed import ParsedDocument
from app.services.chunking.chunker import chunk_document
from app.services.facts.extract import extract_facts
from app.services.facts.store import get_facts_store
from app.services.graph.extract import extract_graph
from app.services.graph.store import (GraphIntegrityError, get_graph_store, validate_relation,
                                      verify_quote_grounded)

from .embedder import get_embedder
from .index import get_index

log = get_logger("build")


def index_parsed_document(parsed: ParsedDocument, tenant_id: str = "default",
                          index_version: str = "v1") -> int:
    generation = "gen-" + uuid.uuid4().hex[:16]          # unique per ingest (the activation key)

    # ── FACTS (replace-on-reingest by generation) ──
    facts = extract_facts(parsed, generation_id=generation, tenant_id=tenant_id,
                          index_version=index_version)
    fs = get_facts_store()
    fs.upsert(facts)
    fs.deactivate_document_except(parsed.doc_id, generation)

    # ── GRAPH-lite (same generation; every edge carries enforced source_refs) ──
    g_entities, g_relations = extract_graph(parsed, generation_id=generation, tenant_id=tenant_id)

    # defense-in-depth: drop any edge whose quote is NOT a substring of its cited block
    # (rule extraction always grounds; this guards a future LLM extractor from ungrounded edges).
    def _block_text(doc_id: str, page: int) -> str | None:
        if doc_id != parsed.doc_id:
            return None
        return "\n".join(b.text or "" for pg in parsed.pages if pg.page_number == page for b in pg.blocks)

    def _keep(r) -> bool:
        # DROP (don't crash ingest) an edge that can't be cited to an exact region: the store's
        # validate_relation still RAISES for direct callers, so the hard contract is intact.
        if not verify_quote_grounded(r, _block_text):
            return False
        try:
            validate_relation(r)   # requires doc/page/bbox/quote
            return True
        except GraphIntegrityError:
            return False

    kept = [r for r in g_relations if _keep(r)]
    if len(kept) < len(g_relations):
        log.info("graph_edges_dropped", doc_id=parsed.doc_id,
                 count=len(g_relations) - len(kept), reason="ungrounded_or_no_bbox")

    gs = get_graph_store()
    gs.upsert_entities(g_entities)
    gs.upsert_relations(kept)   # every upserted edge has doc/page/bbox/quote (enforced)
    gs.deactivate_document_except(parsed.doc_id, generation)

    # ── chunks -> hybrid index (replace-on-reingest by the SAME generation) ──
    chunks = chunk_document(parsed, tenant_id=tenant_id, index_version=index_version,
                            generation_id=generation)
    children = [c for c in chunks if c.is_child]
    if not children:
        return 0
    embedder = get_embedder()
    for c in children:
        c.embedding_model_id = embedder.model_id
    dense, sparse = embedder.embed([c.text for c in children])
    index = get_index()
    index.upsert(children, dense, sparse)
    index.deactivate_document_except(parsed.doc_id, generation)
    return len(children)
