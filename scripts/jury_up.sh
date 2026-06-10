#!/usr/bin/env bash
# TZ one-command launch (GEO_RAG_IMPLEMENTATION_PLAN §28):
#   docker compose up --build  →  API + infra on :8000
#
# From kernel/:  bash scripts/jury_up.sh
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_env.sh
source "$(dirname "$0")/_env.sh"

export COMPOSE_PROFILES=remote
echo "Starting Kernel (profile=remote): postgres redis qdrant neo4j backend worker ..."
docker compose up --build -d

echo "Waiting for /health ..."
for _ in $(seq 1 90); do
  if curl -sf http://localhost:8000/health >/dev/null 2>&1; then
    echo ""
    echo "Ready."
    echo "  health:  http://localhost:8000/health"
    echo "  OpenAPI: http://localhost:8000/docs"
    echo "  UI:      http://localhost:8000/app  (build: cd frontend/react && npm run build)"
    curl -s http://localhost:8000/health
    echo ""
    exit 0
  fi
  sleep 2
done
echo "ERROR: API did not become healthy in 3 min. Logs:"
docker compose logs --tail=40 backend
exit 1
