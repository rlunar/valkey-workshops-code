#!/usr/bin/env bash
# Run valkey-benchmark against the Valkey Bundle, from inside its container.
#
#   ./bench.sh [valkey-benchmark options] COMMAND [ARGS...]
#
# valkey-benchmark reads the password only from -a or -u, so this script runs it in the
# valkey-bundle container and passes "$VALKEY_PASSWORD" from the container's environment:
# the password is never on your command line or in your shell history.
#
# --dataset FILE: a file on the instance is copied into the container first, because
# valkey-benchmark runs there.
#
# Always give a COMMAND: without one valkey-benchmark runs its default tests, which write
# keys such as key:__rand_int__ and mylist outside this module's perf: prefix.
set -euo pipefail

if [ $# -eq 0 ]; then
  echo "usage: $0 [valkey-benchmark options] COMMAND [ARGS...]" >&2
  exit 2
fi

args=()
while [ $# -gt 0 ]; do
  if [ "$1" = "--dataset" ] && [ $# -gt 1 ] && [ -f "$2" ]; then
    inside="/tmp/perf-$(basename "$2")"
    docker cp "$2" "valkey-bundle:$inside" > /dev/null
    args+=(--dataset "$inside")
    shift 2
  else
    args+=("$1")
    shift
  fi
done

exec docker exec valkey-bundle sh -c 'exec valkey-benchmark -a "$VALKEY_PASSWORD" "$@"' valkey-benchmark "${args[@]}"
