#!/usr/bin/env bash
# Start, wire and inspect the Redis OSS source and the Valkey target.
# Sourced by lab.sh after lib/common.sh and lib/config.sh.

ping_ok() { [ "$(cli "$1" PING 2>/dev/null | tr -d '\r')" = PONG ]; }
sentinel_ping_ok() { [ "$(sentinel_cli "$1" PING 2>/dev/null | tr -d '\r')" = PONG ]; }

start_data_node() {
  local node=$1 image=$2 binary=$3
  stage_node "$node" "$(render_node_conf "$node")" >/dev/null
  start_server "$node" "$image" "$binary"
}

start_sentinel() {
  local node=$1 image=$2 binary=$3 primary=$4
  local dir="$NODES_DIR/$node"
  stage_node "$node" "$(render_sentinel_conf "$primary")" >/dev/null
  docker rm -f "$(cname "$node")" >/dev/null 2>&1 || true
  docker volume rm "${NETWORK}-${node}" >/dev/null 2>&1 || true
  docker volume create --label "$LABEL" "${NETWORK}-${node}" >/dev/null
  docker create --name "$(cname "$node")" --hostname "$node" --network "$NETWORK" --network-alias "$node" \
    --label "$LABEL" -v "${NETWORK}-${node}:/data" \
    "$image" "$binary" /data/node.conf --sentinel >/dev/null
  docker cp "$dir/." "$(cname "$node"):/data/" >/dev/null
  docker start "$(cname "$node")" >/dev/null
}

wait_nodes() {
  local node
  for node in "$@"; do
    wait_until 60 "$node to answer PING" ping_ok "$node"
  done
}

# create_cluster <node...>: three primaries with one replica each.
create_cluster() {
  local nodes=("$@") addresses=() node
  for node in "${nodes[@]}"; do
    addresses+=("$(node_ip "$node"):${PORT}")
  done
  cli "${nodes[0]}" --cluster create "${addresses[@]}" --cluster-replicas 1 --cluster-yes >/dev/null
  wait_until 60 "cluster_state:ok on ${nodes[0]}" cluster_ok "${nodes[0]}"
}
cluster_ok() { [ "$(info_cluster "$1" cluster_state)" = ok ]; }
info_cluster() { cli "$1" CLUSTER INFO | tr -d '\r' | sed -n "s/^$2://p"; }

up_source() {
  local node
  for node in $(source_nodes); do
    start_data_node "$node" "$REDIS_IMAGE" redis-server
  done
  # shellcheck disable=SC2046
  wait_nodes $(source_nodes)
  case "$TOPOLOGY" in
    sentinel)
      # Sentinel monitors by IP: a replica configured by host name gets
      # "+fix-slave-config", a forced REPLICAOF and its clients killed.
      cli redis-2 REPLICAOF "$(node_ip redis-1)" "$PORT" >/dev/null
      wait_until 60 "redis-2 to sync" replica_synced redis-2
      for node in $(source_sentinels); do
        start_sentinel "$node" "$REDIS_IMAGE" redis-server "$(node_ip redis-1)"
      done
      for node in $(source_sentinels); do
        wait_until 60 "$node to answer PING" sentinel_ping_ok "$node"
      done
      # shellcheck disable=SC2046
      wait_until 60 "Redis sentinels to agree on redis-1" sentinels_see_primary "$(node_ip redis-1)" $(source_sentinels)
      ;;
    cluster)
      # shellcheck disable=SC2046
      create_cluster $(source_nodes)
      ;;
  esac
  log "Source ready: Redis OSS ${REDIS_VERSION} ${TOPOLOGY} (TLS=${TLS}, ACL=${ACL})"
}

# Valkey nodes start empty and unwired; each strategy decides how they join.
up_target() {
  local node
  for node in $(target_nodes); do
    start_data_node "$node" "$VALKEY_IMAGE" valkey-server
  done
  # shellcheck disable=SC2046
  wait_nodes $(target_nodes)
  # Simulate a payload larger than the target accepts (RESTORE limit), without
  # building multi-gigabyte keys: TARGET_PROTO_MAX_BULK_LEN=16mb.
  if [ -n "${TARGET_PROTO_MAX_BULK_LEN:-}" ]; then
    for node in $(target_nodes); do
      cli "$node" CONFIG SET proto-max-bulk-len "$TARGET_PROTO_MAX_BULK_LEN" >/dev/null
    done
  fi
  log "Target nodes ready: Valkey ${VALKEY_VERSION} (empty, not yet wired)"
}

replica_synced() {
  [ "$(info_field "$1" replication master_link_status)" = up ] \
    && [ "$(info_field "$1" replication master_sync_in_progress)" = 0 ]
}

# sentinels_see_primary <ip> <sentinel...>
sentinels_see_primary() {
  local ip=$1 node
  shift
  for node in "$@"; do
    [ "$(sentinel_cli "$node" SENTINEL get-master-addr-by-name "$MASTER_NAME" | head -1 | tr -d '\r')" = "$ip" ] || return 1
  done
}

# Wire the target as a self-contained Valkey deployment of the same topology,
# for the tool-based strategies (RIOT, RedisShake, RDB copy).
wire_target() {
  local node
  case "$TOPOLOGY" in
    sentinel)
      cli valkey-2 REPLICAOF "$(node_ip valkey-1)" "$PORT" >/dev/null
      wait_until 60 "valkey-2 to sync" replica_synced valkey-2
      for node in $(target_sentinels); do
        start_sentinel "$node" "$VALKEY_IMAGE" valkey-server "$(node_ip valkey-1)"
      done
      # shellcheck disable=SC2046
      wait_until 60 "Valkey sentinels to agree on valkey-1" sentinels_see_primary "$(node_ip valkey-1)" $(target_sentinels)
      ;;
    cluster)
      # shellcheck disable=SC2046
      create_cluster $(target_nodes)
      ;;
  esac
}

# Primary that receives writes in each deployment.
source_entry() { echo redis-1; }
target_entry() {
  local node
  for node in $(target_nodes); do
    if [ "$(info_field "$node" replication role)" = master ]; then
      echo "$node"
      return 0
    fi
  done
  echo valkey-1
}

status() {
  local node
  printf '%-20s %-10s %-8s %s\n' NODE ENGINE ROLE DETAIL
  for node in $(source_nodes) $(target_nodes); do
    node_exists "$node" || continue
    if [ "$(docker inspect -f '{{.State.Running}}' "$(cname "$node")")" != true ]; then
      printf '%-20s %-10s %-8s %s\n' "$node" - stopped -
      continue
    fi
    local server role detail
    server=$(cli "$node" INFO server 2>/dev/null | tr -d '\r' || true)
    role=$(info_field "$node" replication role 2>/dev/null || true)
    if printf '%s' "$server" | grep -q '^valkey_version:'; then
      detail="valkey $(printf '%s' "$server" | sed -n 's/^valkey_version://p')"
    else
      detail="redis $(printf '%s' "$server" | sed -n 's/^redis_version://p')"
    fi
    printf '%-20s %-10s %-8s keys=%s\n' "$node" "${detail%% *}" "$role" "$(cli "$node" DBSIZE 2>/dev/null | tr -d '\r') (${detail#* })"
  done
  for node in $(source_sentinels) $(target_sentinels); do
    node_exists "$node" || continue
    local engine
    engine=$(sentinel_cli "$node" INFO server 2>/dev/null | tr -d '\r' | grep -q '^valkey_version:' && echo valkey || echo redis)
    printf '%-20s %-10s %-8s primary=%s\n' "$node" "$engine" sentinel \
      "$(sentinel_cli "$node" SENTINEL get-master-addr-by-name "$MASTER_NAME" 2>/dev/null | head -1 | tr -d '\r' || true)"
  done
}

down() {
  local ids
  ids=$(docker ps -aq --filter "label=$LABEL")
  # shellcheck disable=SC2086 # one id per word
  [ -n "$ids" ] && docker rm -f $ids >/dev/null
  ids=$(docker volume ls -q --filter "label=$LABEL")
  # shellcheck disable=SC2086
  [ -n "$ids" ] && docker volume rm $ids >/dev/null
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
  rm -rf "${RUNTIME_DIR:?}/${NETWORK:?}"
  log "Removed every lab container, volume and the ${NETWORK} network"
}

# slowlog: commands slower than 10 ms on every running data node, slowest first.
# Data nodes log anything over 10 ms (slowlog-log-slower-than in render_node_conf).
slowlog() {
  local node
  for node in $(source_nodes) $(target_nodes); do
    node_exists "$node" || continue
    [ "$(docker inspect -f '{{.State.Running}}' "$(cname "$node")")" = true ] || continue
    printf '== %s\n' "$node"
    cli "$node" --json SLOWLOG GET 128 2>/dev/null | python3 -c '
import json, sys
# RESTORE payloads are binary: decode leniently and show long or unprintable arguments as "…".
rows = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "null") or []
rows.sort(key=lambda r: -r[2])
for r in rows[:8]:
    args = " ".join(a if len(a) <= 48 and a.isprintable() else "…" for a in map(str, r[3]))[:70]
    print(f"  {r[2] / 1000:9.1f} ms  {args}")
if not rows:
    print("  (nothing over 10 ms)")
'
  done
}
