#!/usr/bin/env bash
# Seed (or --purge) the curated, connected demo knowledge graph for the /app graph panel.
#   bash scripts/seed_demo_graph.sh           # wipe graph + seed demo graph
#   bash scripts/seed_demo_graph.sh --purge   # remove the demo graph
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_py.sh
source "$(dirname "$0")/_py.sh"
kernel_run --extra stores python scripts/seed_demo_graph.py "$@"
