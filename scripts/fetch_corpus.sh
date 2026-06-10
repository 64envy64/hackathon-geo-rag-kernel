#!/usr/bin/env bash
# Stage textbook PDFs (A/B) into data/corpus/ for bake-off, ingest, and eval.
# Files are NOT redistributed — copy from the hackathon parent dir or place manually.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/_env.sh
source "$(dirname "$0")/_env.sh"

mkdir -p data/corpus

A="geokniga-geologiya-i-geohimiya-nefti-i-gaza.img.pdf"
B="geokniga-geologiya-i-geohimiya-nefti-i-gaza_6.img.pdf"

stage_one() {
  local name="$1"
  local dest="data/corpus/${name}"
  if [[ -f "$dest" ]]; then
    echo "ok: $dest"
    return 0
  fi
  for src in "../${name}" "../../${name}" "${name}"; do
    if [[ -f "$src" ]]; then
      cp -f "$src" "$dest"
      echo "copied: $src -> $dest"
      return 0
    fi
  done
  # Windows / duplicate downloads: geokniga...img (2).pdf, ..._6.img (1).pdf
  shopt -s nullglob
  if [[ "$name" == *"_6.img"* ]]; then
    for src in ../*geokniga*_6*.pdf ../*geokniga*"_6"*.pdf; do
      if [[ -f "$src" ]]; then
        cp -f "$src" "$dest"
        echo "copied (fuzzy B): $src -> $dest"
        return 0
      fi
    done
  else
    for src in ../*geokniga*.pdf; do
      [[ "$src" == *"_6"* ]] && continue
      if [[ -f "$src" ]]; then
        cp -f "$src" "$dest"
        echo "copied (fuzzy A): $src -> $dest"
        return 0
      fi
    done
  fi
  echo "MISSING: $name"
  echo "  place at hackathon/${name} OR kernel/data/corpus/${name}"
  return 1
}

MISS=0
stage_one "$A" || MISS=1
stage_one "$B" || MISS=1

if [[ "$MISS" -ne 0 ]]; then
  echo ""
  echo "Corpus incomplete — bake-off/eval questions for A/B will skip until PDFs are staged."
  exit 1
fi
echo "Corpus A/B ready under data/corpus/"
