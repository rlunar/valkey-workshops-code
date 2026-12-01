#!/usr/bin/env bash
# Download a pinned chart from the Valkey Helm repository into this folder and check its SHA-256.
#
#   ./fetch-chart.sh valkey            -> valkey-1.0.0.tgz
#   ./fetch-chart.sh valkey-operator   -> valkey-operator-0.10.1.tgz
#
# It runs `helm pull valkey/<chart> --version <version>`, and tries again up to 5 times:
# the charts are GitHub release files, and that download sometimes fails with status 618.
set -euo pipefail
cd "$(dirname "$0")"

case "${1:-}" in
  valkey)          version=1.0.0  sha=efb890856be4b2b4378a5332ff74c0366f0d6147951bd89c405912b43c0389e7 ;;
  valkey-operator) version=0.10.1 sha=d271349736e77b4ccd4523ed3f7b8f3648242ca7a2a8d3d8f79f0a23f7d891a1 ;;
  *) echo "usage: $0 valkey|valkey-operator" >&2; exit 2 ;;
esac
file="$1-$version.tgz"

if [ ! -s "$file" ]; then
  echo "helm pull valkey/$1 --version $version"
  for attempt in 1 2 3 4 5; do
    helm pull "valkey/$1" --version "$version" && break
    [ "$attempt" = 5 ] && { echo "download failed 5 times; run the script again in a minute" >&2; exit 1; }
    sleep "$attempt"
  done
fi

if command -v sha256sum > /dev/null; then sum=$(sha256sum "$file"); else sum=$(shasum -a 256 "$file"); fi
sum=${sum%% *}
[ "$sum" = "$sha" ] || { rm -f "$file"; echo "$file does not match the pinned SHA-256; deleted" >&2; exit 1; }
echo "$file: SHA-256 OK"
