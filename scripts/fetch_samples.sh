#!/usr/bin/env bash
# Download the open-access demo/eval report that is intentionally not committed to git.
set -euo pipefail
cd "$(dirname "$0")/.."

url="https://www.ngtp.ru/rub/11/36_2015.pdf"
out="data/samples/ngtp_36_2015_palyanovskoye_bazhenov.pdf"
sha="13e2f3e8fa3fd19098c7edb1e00ce0981e52b3467f370ec3b1b8c22dbc7df3ef"

mkdir -p "$(dirname "$out")"

hash_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    LC_ALL=C LANG=C shasum -a 256 "$1" | awk '{print $1}'
  fi
}

if [[ -f "$out" ]]; then
  got="$(hash_file "$out")"
  if [[ "$got" == "$sha" ]]; then
    echo "sample already present: $out"
    exit 0
  fi
  echo "existing sample has unexpected sha256 ($got); re-downloading"
  rm -f "$out"
fi

tmp="$out.tmp"
curl -fL --retry 3 --retry-delay 2 "$url" -o "$tmp"
got="$(hash_file "$tmp")"
if [[ "$got" != "$sha" ]]; then
  rm -f "$tmp"
  echo "sha256 mismatch for $url: expected $sha got $got" >&2
  exit 1
fi
mv "$tmp" "$out"
echo "downloaded: $out"
