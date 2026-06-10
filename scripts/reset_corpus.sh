#!/usr/bin/env bash
# DESTRUCTIVE demo-prep: wipe the persisted corpus (Postgres docs/jobs/facts + Qdrant 'chunks'
# collection + the whole Neo4j graph) for a clean recording. Requires explicit --yes.
# Rendered PNGs and uploaded blobs on disk are left alone. Run a fresh ingest afterwards.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_env.sh
source "$(dirname "$0")/_env.sh"
# shellcheck source=scripts/_py.sh
source "$(dirname "$0")/_py.sh"

if [[ "${1:-}" != "--yes" ]]; then
  echo "This ERASES all ingested documents/facts/chunks/graph from Postgres, Qdrant, and Neo4j."
  echo "Re-run with:  bash scripts/reset_corpus.sh --yes"
  exit 1
fi

kernel_py - <<'PY'
from app.settings import get_settings
s = get_settings()
from app.services.graph.store import get_graph_store
gs = get_graph_store()
if hasattr(gs, "_driver"):
    with gs._driver.session() as sess:
        sess.run("MATCH (n) DETACH DELETE n")
    print("neo4j: wiped ->", gs.counts())
from app.services.indexing.index import get_index
idx = get_index()
if hasattr(idx, "c"):
    try:
        idx.c.delete_collection("chunks"); print("qdrant: 'chunks' deleted")
    except Exception as e:  # noqa: BLE001
        print("qdrant:", e)
import sqlalchemy as sa
from app.stores.pg import get_engine
with get_engine(s.postgres_dsn).begin() as c:
    for t in ("facts", "jobs", "documents", "model_call_audit"):
        try:
            c.execute(sa.text(f"TRUNCATE TABLE {t} CASCADE"))
        except Exception as e:  # noqa: BLE001
            print(f"  {t}:", e)
print("postgres: truncated. CLEAN SLATE — now reingest the demo corpus.")
PY
