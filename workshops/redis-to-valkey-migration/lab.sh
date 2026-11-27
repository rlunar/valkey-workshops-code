#!/usr/bin/env bash
# Redis OSS 7.2 to Valkey migration lab.
#
#   ./lab.sh init                     create the shared secrets and TLS certificates
#   ./lab.sh up                       start the Redis OSS source and empty Valkey nodes
#   ./lab.sh load mixed|big|strings   load test data into the source (options pass through)
#   ./lab.sh migrate <strategy>       migrate the data (see ./lab.sh help)
#   ./lab.sh writes <ops/s> <seconds> run a sustained write load against the source
#   ./lab.sh live <strategy> <ops/s> <seconds>  migrate while that write load runs
#   ./lab.sh verify                   compare every key of source and target
#   ./lab.sh status                   show each node's engine, role and key count
#   ./lab.sh cli <node> [args...]     valkey-cli on a node as admin (TLS when enabled)
#   ./lab.sh slowlog                  commands slower than 10 ms on each node
#   ./lab.sh down                     remove every lab container, volume and network
#
# The scenario comes from the environment (all images are Alpine):
#   TOPOLOGY=standalone|sentinel|cluster  TLS=on|off  ACL=on|off
#   VALKEY_VERSION=7.2|8.0|8.1|9.0|9.1|9.2  REDIS_VERSION=7.2

set -Eeuo pipefail

LAB_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/common.sh
. "$LAB_ROOT/lib/common.sh"
# shellcheck source=lib/config.sh
. "$LAB_ROOT/lib/config.sh"
# shellcheck source=lib/topology.sh
. "$LAB_ROOT/lib/topology.sh"
# shellcheck source=lib/strategies.sh
. "$LAB_ROOT/lib/strategies.sh"

usage() {
  sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
  cat <<'EOF'

Strategies (./lab.sh migrate <strategy>):
  native        Replication from Redis to Valkey, then cut over:
                standalone REPLICAOF; sentinel replicas + SENTINEL FAILOVER;
                cluster nodes join as replicas + CLUSTER FAILOVER.
  rdb           Offline: BGSAVE on Redis, copy dump.rdb, start Valkey from it
                (standalone and sentinel).
  riot          RIOT replicate. MODE=scan|live (default scan), STRUCT=on|off
                (default off = DUMP/RESTORE), MEM_LIMIT (default RIOT's 10MB).
  redisshake    RedisShake. READER=sync|scan|rdb (default sync).
EOF
}

main() {
  local command=${1:-help}
  [ $# -gt 0 ] && shift
  case "$command" in
    help|-h|--help) usage; return 0 ;;
  esac
  validate_scenario
  ensure_secrets
  case "$command" in
    init) ensure_certs ;;
    up)
      [ "$TLS" = on ] && ensure_certs
      mkdir -p "$RUNTIME_DIR/certs"
      ensure_network
      up_source
      up_target
      ;;
    load) python_tool generate.py "$(source_entry)" "$@" ;;
    writes) python_tool writes.py "$(source_entry)" "$@" ;;
    verify) python_tool verify.py "$(source_entry)" "$(target_entry)" "$@" ;;
    migrate) migrate "$@" ;;
    live)
      # live <strategy> <ops/s> <seconds>: migrate while a write load runs.
      [ $# -ge 3 ] || die "usage: ./lab.sh live <strategy> <ops/s> <seconds>"
      local strategy=$1 rate=$2 seconds=$3 writer
      mkdir -p "$TOOLS_DIR"
      export WRITES_FLAG="$TOOLS_DIR/writes.running"
      touch "$WRITES_FLAG"
      ( python_tool writes.py "$(source_entry)" "$rate" "$seconds"; rm -f "$WRITES_FLAG" ) &
      writer=$!
      sleep 3
      migrate "$strategy"
      wait "$writer"
      ;;
    status) status ;;
    cli)
      [ $# -ge 1 ] || die "usage: ./lab.sh cli <node> [valkey-cli arguments]"
      cli "$@"
      ;;
    slowlog) slowlog ;;
    down) down ;;
    *) usage >&2; die "unknown command: $command" ;;
  esac
}

main "$@"
