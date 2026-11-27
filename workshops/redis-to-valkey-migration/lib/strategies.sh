#!/usr/bin/env bash
# Migration strategies. Each one leaves the source untouched until it has been
# verified, prints its timings, and returns non-zero when verification fails.
# Sourced by lab.sh.

# replication_lag <replica>: bytes the replica is behind its primary.
replication_lag() {
  local replica=$1 primary_offset replica_offset primary
  primary=$(info_field "$replica" replication master_host)
  primary_offset=$(info_field "$primary" replication master_repl_offset)
  replica_offset=$(info_field "$replica" replication slave_repl_offset)
  echo $((primary_offset - replica_offset))
}
caught_up() { [ "$(replication_lag "$1")" -le 0 ]; }

verify_now() { python_tool verify.py "$(source_entry)" "$1"; }

# Under ./lab.sh live the write load runs in the background; strategies wait for
# it to finish before the final drain and verification.
writes_running() { [ -n "${WRITES_FLAG:-}" ] && [ -e "$WRITES_FLAG" ]; }
wait_for_writes() {
  if writes_running; then
    log "Streaming live writes; waiting for the write load to finish before cutover"
    while writes_running; do sleep 1; done
  fi
}

# --- native: standalone -------------------------------------------------------
native_standalone() {
  local started
  started=$(date +%s)
  log "valkey-1: REPLICAOF redis-1 ${PORT}"
  cli valkey-1 REPLICAOF redis-1 "$PORT" >/dev/null
  wait_until 1800 "valkey-1 full sync from redis-1" replica_synced valkey-1
  log "Full sync finished in $(( $(date +%s) - started ))s; streaming writes until cutover"
  wait_for_writes
  wait_until 300 "valkey-1 to catch up" caught_up valkey-1
  verify_now valkey-1
  # Cutover: stop writes on the source, drain the stream, promote Valkey.
  cli redis-1 CLIENT PAUSE 30000 WRITE >/dev/null
  wait_until 60 "valkey-1 to drain the last writes" caught_up valkey-1
  cli valkey-1 REPLICAOF NO ONE >/dev/null
  log "valkey-1 promoted to primary; point clients at valkey-1 (redis-1 stays paused for 30s)"
}

# --- native: sentinel ---------------------------------------------------------
# follows <replica> <primary-ip>: replicating from that primary, link up and synced.
follows() {
  [ "$(info_field "$1" replication master_host)" = "$2" ] && replica_synced "$1"
}

sentinel_knows_replica() {
  local sentinel=$1 ip=$2
  sentinel_cli "$sentinel" SENTINEL REPLICAS "$MASTER_NAME" | tr -d '\r' | grep -qx "$ip"
}

# Replace one Sentinel process with valkey-sentinel in place: same container
# name, address and saved state (/data/node.conf), new image.
replace_sentinel_in_place() {
  local node=$1
  docker rm -f "$(cname "$node")" >/dev/null
  docker create --name "$(cname "$node")" --hostname "$node" --network "$NETWORK" --network-alias "$node" \
    --label "$LABEL" -v "${NETWORK}-${node}:/data" \
    "$VALKEY_IMAGE" valkey-server /data/node.conf --sentinel >/dev/null
  docker start "$(cname "$node")" >/dev/null
  wait_until 60 "$node (now Valkey) to answer PING" sentinel_ping_ok "$node"
}

native_sentinel() {
  local node started valkey1 sentinels
  sentinels=$(source_sentinels)
  started=$(date +%s)
  # Use the address Sentinel monitors (an IP here). A replica that names its
  # primary differently gets "+fix-slave-config": Sentinel re-issues REPLICAOF
  # and kills the replica's normal client connections.
  local primary_ip
  primary_ip=$(node_ip redis-1)
  for node in valkey-1 valkey-2; do
    log "${node}: REPLICAOF ${primary_ip} ${PORT} (redis-1, as Sentinel sees it)"
    cli "$node" REPLICAOF "$primary_ip" "$PORT" >/dev/null
  done
  wait_until 1800 "valkey-1 full sync" replica_synced valkey-1
  wait_until 1800 "valkey-2 full sync" replica_synced valkey-2
  log "Valkey replicas synced in $(( $(date +%s) - started ))s"
  wait_for_writes
  wait_until 120 "valkey-1 to catch up" caught_up valkey-1
  verify_now valkey-1

  # Steer the election: Redis replicas can never be promoted, valkey-1 wins.
  cli redis-2 CONFIG SET replica-priority 0 >/dev/null
  cli valkey-1 CONFIG SET replica-priority 10 >/dev/null
  cli valkey-2 CONFIG SET replica-priority 100 >/dev/null
  valkey1=$(node_ip valkey-1)
  for node in $sentinels; do
    wait_until 60 "$node to discover valkey-1" sentinel_knows_replica "$node" "$valkey1"
  done
  log "SENTINEL FAILOVER ${MASTER_NAME}"
  sentinel_cli redis-sentinel-1 SENTINEL FAILOVER "$MASTER_NAME" >/dev/null
  # shellcheck disable=SC2086
  wait_until 120 "every Sentinel to report valkey-1 as primary" sentinels_see_primary "$valkey1" $sentinels
  log "Failover done in $(( $(date +%s) - started ))s total; valkey-1 is the primary"
  # Sentinel moves replicas to the new primary one at a time (parallel-syncs 1).
  # Retire Redis only once every Valkey replica follows valkey-1: after the
  # SENTINEL RESET below, a replica still pointing at a stopped Redis node is
  # forgotten and never repointed.
  wait_until 300 "valkey-2 to follow valkey-1 (failover finished)" follows valkey-2 "$valkey1"

  # Retire Redis: the old primary is now a replica of Valkey. Stop both Redis
  # nodes, swap each Sentinel to valkey-sentinel in place, then forget the
  # stopped replicas.
  docker stop "$(cname redis-1)" "$(cname redis-2)" >/dev/null
  for node in $sentinels; do
    replace_sentinel_in_place "$node"
  done
  for node in $sentinels; do
    sentinel_cli "$node" SENTINEL RESET "$MASTER_NAME" >/dev/null
    sleep 2
  done
  # shellcheck disable=SC2086
  wait_until 120 "the Valkey Sentinels to agree on valkey-1" sentinels_see_primary "$valkey1" $sentinels
  wait_until 120 "valkey-2 to follow valkey-1" replica_synced valkey-2
  log "Sentinels now run Valkey ${VALKEY_VERSION}; Redis nodes stopped (docker start $(cname redis-1) $(cname redis-2) to inspect)"
}

# --- native: cluster ----------------------------------------------------------
cluster_node_id() { cli "$1" CLUSTER MYID | tr -d '\r'; }
known_nodes_at_least() { [ "$(info_cluster "$1" cluster_known_nodes)" -ge "$2" ]; }
is_primary() { [ "$(info_field "$1" replication role)" = master ]; }

native_cluster() {
  local started i redis_primaries=() pairs=() node primary id seed_ip
  started=$(date +%s)
  # The three Redis primaries, in slot order.
  for node in redis-1 redis-2 redis-3 redis-4 redis-5 redis-6; do
    is_primary "$node" && redis_primaries+=("$node")
  done
  [ "${#redis_primaries[@]}" -eq 3 ] || die "expected 3 Redis primaries, found ${#redis_primaries[@]}"

  # 1. Join: every Valkey node meets the Redis cluster (CLUSTER MEET needs an IP).
  seed_ip=$(node_ip redis-1)
  for node in $(target_nodes); do
    cli "$node" CLUSTER MEET "$seed_ip" "$PORT" >/dev/null
  done
  wait_until 120 "all 12 nodes to know each other" known_nodes_at_least redis-1 12
  for node in $(target_nodes); do
    wait_until 120 "$node to see all 12 nodes" known_nodes_at_least "$node" 12
  done
  log "Valkey nodes joined the Redis cluster in $(( $(date +%s) - started ))s"

  # 2. Replicate: two Valkey replicas per shard (valkey-1/4, valkey-2/5, valkey-3/6).
  for i in 0 1 2; do
    primary=${redis_primaries[$i]}
    id=$(cluster_node_id "$primary")
    cli "valkey-$((i + 1))" CLUSTER REPLICATE "$id" >/dev/null
    cli "valkey-$((i + 4))" CLUSTER REPLICATE "$id" >/dev/null
    pairs+=("${primary}=valkey-$((i + 1))")
  done
  for node in $(target_nodes); do
    wait_until 1800 "$node full sync" replica_synced "$node"
  done
  wait_for_writes
  for node in $(target_nodes); do
    wait_until 120 "$node to catch up" caught_up "$node"
  done
  log "Valkey replicas synced in $(( $(date +%s) - started ))s"
  local IFS_save=$IFS
  IFS=,
  python_tool verify.py --pairs "${pairs[*]}"
  IFS=$IFS_save

  # 3. Cut over: each first Valkey replica takes over its shard.
  for i in 1 2 3; do
    cli "valkey-$i" CLUSTER FAILOVER >/dev/null
  done
  for i in 1 2 3; do
    wait_until 60 "valkey-$i to become primary" is_primary "valkey-$i"
  done
  log "Valkey owns every slot after $(( $(date +%s) - started ))s"

  # 4. Retire Redis: del-node forgets each Redis node on every Valkey node and
  # shuts it down. Every Redis node is a replica now, so no slots move.
  for node in $(source_nodes); do
    id=$(cluster_node_id "$node")
    cli valkey-1 --cluster del-node "$(node_ip valkey-1):${PORT}" "$id" >/dev/null
  done
  wait_until 60 "valkey-1 to know only the 6 Valkey nodes" known_nodes_exactly valkey-1 6
  wait_until 60 "cluster_state:ok" cluster_ok valkey-1
  cli valkey-1 --cluster check "$(node_ip valkey-1):${PORT}" | tail -3
  log "Redis nodes removed; the cluster is 3 Valkey primaries with one Valkey replica each"
}
known_nodes_exactly() { [ "$(info_cluster "$1" cluster_known_nodes)" -eq "$2" ]; }

# --- shared by the tool-based strategies --------------------------------------
# uri <host>: a redis:// or rediss:// URI with the migrator identity.
uri() {
  local scheme=redis
  [ "$TLS" = on ] && scheme=rediss
  printf '%s://%s:%s@%s:%s\n' "$scheme" "$(migrator_user)" "$(migrator_password)" "$1" "$PORT"
}

# private_file <name>: a 0600 file in .runtime/tools for credentials-bearing
# tool configuration, mounted read-only into the tool container.
private_file() {
  mkdir -p "$TOOLS_DIR"
  chmod 0700 "$TOOLS_DIR"
  local file="$TOOLS_DIR/$1"
  install -m 0600 /dev/null "$file"
  echo "$file"
}

# Every source primary (cluster) or the one source primary.
source_primaries() {
  local node
  for node in $(source_nodes); do
    is_primary "$node" && echo "$node"
  done
}

# --- RIOT ---------------------------------------------------------------------
# MODE=scan|live|liveonly  STRUCT=on|off  MEM_LIMIT=<size>  COMPARE=QUICK|FULL|NONE
# THREADS, BATCH, READ_THREADS pass through to RIOT.
migrate_riot() {
  local mode=${MODE:-scan} args node started
  wire_target
  args=$(private_file riot.args)
  {
    echo "--mode=${mode}"
    echo "--compare=${COMPARE:-QUICK}"
    echo "--progress=LOG"
    echo "--threads=${THREADS:-4}"
    echo "--batch=${BATCH:-50}"
    echo "--read-threads=${READ_THREADS:-1}"
    [ -n "${MEM_LIMIT:-}" ] && echo "--mem-limit=${MEM_LIMIT}"
    [ -n "${EVENT_QUEUE:-}" ] && echo "--event-queue=${EVENT_QUEUE}"
    [ "${STRUCT:-off}" = on ] && echo "--struct"
    # Live mode stops after this many seconds without a new keyspace event.
    [ "$mode" != scan ] && echo "--idle-timeout=${IDLE_TIMEOUT:-15}"
    if [ "$TOPOLOGY" = cluster ]; then
      echo "--source-cluster"
      echo "--target-cluster"
    fi
    [ "$TLS" = on ] && echo "--cacert=/certs/ca.crt"
    uri "$(source_entry)"
    uri "$(target_entry)"
  } >"$args"
  if [ "$mode" != scan ]; then
    # RIOT's live modes read keyspace notifications; the source must emit them.
    for node in $(source_primaries); do
      cli "$node" CONFIG SET notify-keyspace-events KEA >/dev/null
    done
  fi
  started=$(date +%s)
  log "RIOT ${RIOT_IMAGE#*:} replicate --mode=${mode} struct=${STRUCT:-off} mem-limit=${MEM_LIMIT:-10MB (default)}"
  docker run --rm --name "$(cname riot)" --label "$LABEL" --network "$NETWORK" \
    -v "$args:/args/riot.args:ro" -v "$RUNTIME_DIR/certs:/certs:ro" \
    "$RIOT_IMAGE" replicate @/args/riot.args
  log "RIOT finished in $(( $(date +%s) - started ))s"
  verify_now "$(target_entry)"
}

# --- RDB snapshots --------------------------------------------------------------
# bgsave_to <node> <host-file>: BGSAVE on a source node, then copy dump.rdb out.
bgsave_to() {
  local node=$1 file=$2 before
  before=$(cli "$node" LASTSAVE | tr -d '\r')
  cli "$node" BGSAVE >/dev/null
  wait_until 1800 "$node BGSAVE" bgsave_done "$node" "$before"
  docker cp "$(cname "$node"):/data/dump.rdb" "$file" >/dev/null
  chmod 0600 "$file"
}
bgsave_done() {
  [ "$(cli "$1" LASTSAVE | tr -d '\r')" != "$2" ] \
    && [ "$(info_field "$1" persistence rdb_bgsave_in_progress)" = 0 ]
}

# rdb: offline copy. Writes after BGSAVE are lost unless the application is
# stopped first, which is why this is the downtime option.
migrate_rdb() {
  if [ "$TOPOLOGY" = cluster ]; then
    log "Cluster RDB files hold keys for one shard each; loading them through RedisShake's rdb reader"
    READER=rdb migrate_redisshake
    return
  fi
  local started dump="$TOOLS_DIR/dump.rdb"
  mkdir -p "$TOOLS_DIR"
  started=$(date +%s)
  bgsave_to redis-1 "$dump"
  log "BGSAVE on redis-1: $(wc -c <"$dump" | tr -d ' ') bytes"
  docker stop "$(cname valkey-1)" >/dev/null
  docker cp "$dump" "$(cname valkey-1):/data/dump.rdb" >/dev/null
  docker start "$(cname valkey-1)" >/dev/null
  wait_until 600 "valkey-1 to load dump.rdb" ping_ok valkey-1
  log "BGSAVE, copy and valkey-1 restart with the Redis RDB took $(( $(date +%s) - started ))s"
  wire_target
  verify_now "$(target_entry)"
}

# --- RedisShake ---------------------------------------------------------------
# READER=sync|scan|rdb  KSN=on|off (scan reader)  RESTORE=panic|rewrite|skip
# MAX_QPS (default 300000 = unlimited)  PIPELINE (default 1024)
shake_endpoint() {
  local node=$1 cluster=false
  [ "$TOPOLOGY" = cluster ] && cluster=true
  cat <<EOF
cluster = ${cluster}
address = "${node}:${PORT}"
username = "$(migrator_user)"
password = "$(migrator_password)"
tls = $([ "$TLS" = on ] && echo true || echo false)
EOF
}

# shake_config <reader-section> <reader-body>
shake_config() {
  cat <<EOF
[$1]
$2

[redis_writer]
$(shake_endpoint "$(target_entry)")

[advanced]
dir = "/tmp/shake"
log_file = "shake.log"
log_level = "info"
log_interval = 5
status_port = 8765
rdb_restore_command_behavior = "${RESTORE:-panic}"
pipeline_count_limit = ${PIPELINE:-1024}
target_redis_max_qps = ${MAX_QPS:-300000}
# Must not exceed the target's proto-max-bulk-len; larger values are written
# with per-element commands instead of RESTORE.
target_redis_proto_max_bulk_len = ${SHAKE_PROTO_MAX_BULK_LEN:-512_000_000}
EOF
}

shake_status() {
  docker run --rm --network "$NETWORK" "$PYTHON_IMAGE" python -c \
    'import json,sys,urllib.request; s=json.load(urllib.request.urlopen("http://redisshake:8765")); print(json.dumps({k: s.get(k) for k in ("consistent", "total_entries_count")}))'
}
shake_consistent() {
  # Fail fast when RedisShake has exited (for example a target that rejects a
  # RESTORE larger than its proto-max-bulk-len and drops the connection).
  if [ "$(docker inspect -f '{{.State.Running}}' "$(cname redisshake)" 2>/dev/null)" != true ]; then
    docker logs --tail 20 "$(cname redisshake)" 2>&1 | sed -E 's/\x1b\[[0-9;]*m//g' >&2
    die "RedisShake exited before it was consistent"
  fi
  shake_status 2>/dev/null | grep -q '"consistent": true'
}

run_shake() {
  local config=$1
  shift
  docker rm -f "$(cname redisshake)" >/dev/null 2>&1 || true
  docker run "$@" --name "$(cname redisshake)" --network-alias redisshake --label "$LABEL" --network "$NETWORK" \
    -v "$config:/conf/shake.toml:ro" -v "$TOOLS_DIR:/rdb:ro" \
    --entrypoint ./redis-shake "$REDISSHAKE_IMAGE" /conf/shake.toml
}

migrate_redisshake() {
  local reader=${READER:-sync} config started node i
  wire_target
  config=$(private_file shake.toml)
  started=$(date +%s)
  case "$reader" in
    sync)
      shake_config sync_reader "$(shake_endpoint "$(source_entry)")
sync_rdb = true
sync_aof = true" >"$config"
      log "RedisShake ${REDISSHAKE_IMAGE##*:} sync reader (PSYNC from every source primary)"
      run_shake "$config" -d >/dev/null
      wait_until 3600 "RedisShake to report consistent" shake_consistent
      log "RedisShake consistent after $(( $(date +%s) - started ))s: $(shake_status)"
      wait_for_writes
      wait_until 600 "RedisShake to drain the last writes" shake_consistent
      verify_now "$(target_entry)"
      log "Stopping RedisShake (in production: pause writes, wait for consistent, then stop)"
      docker logs "$(cname redisshake)" 2>&1 | tail -3
      docker rm -f "$(cname redisshake)" >/dev/null
      ;;
    scan)
      if [ "${KSN:-off}" = on ]; then
        for node in $(source_primaries); do
          cli "$node" CONFIG SET notify-keyspace-events KEA >/dev/null
        done
        # Keyspace events re-send keys the scan already restored. With the
        # default "panic", the first BUSYKEY reply stops RedisShake.
        : "${RESTORE:=rewrite}"
      fi
      shake_config scan_reader "$(shake_endpoint "$(source_entry)")
scan = true
ksn = $([ "${KSN:-off}" = on ] && echo true || echo false)
count = ${SCAN_COUNT:-100}" >"$config"
      log "RedisShake scan reader (SCAN + DUMP/RESTORE, ksn=${KSN:-off})"
      if [ "${KSN:-off}" = on ]; then
        run_shake "$config" -d >/dev/null
        wait_until 3600 "RedisShake to report consistent" shake_consistent
        wait_for_writes
        wait_until 600 "RedisShake to drain the last writes" shake_consistent
        verify_now "$(target_entry)"
        docker rm -f "$(cname redisshake)" >/dev/null
      else
        run_shake "$config" --rm | tail -4
        verify_now "$(target_entry)"
      fi
      ;;
    rdb)
      i=0
      for node in $(source_primaries); do
        i=$((i + 1))
        bgsave_to "$node" "$TOOLS_DIR/dump-${i}.rdb"
        shake_config rdb_reader "filepath = \"/rdb/dump-${i}.rdb\"" >"$config"
        log "RedisShake rdb reader: ${node} dump ($(wc -c <"$TOOLS_DIR/dump-${i}.rdb" | tr -d ' ') bytes)"
        run_shake "$config" --rm | tail -2
      done
      verify_now "$(target_entry)"
      ;;
    *) die "READER must be sync, scan or rdb" ;;
  esac
  log "RedisShake ${reader} finished in $(( $(date +%s) - started ))s"
}

migrate() {
  local strategy=${1:-}
  [ $# -gt 0 ] && shift
  case "$strategy" in
    native)
      case "$TOPOLOGY" in
        standalone) native_standalone ;;
        sentinel) native_sentinel ;;
        cluster) native_cluster ;;
      esac
      ;;
    rdb) migrate_rdb ;;
    riot) migrate_riot "$@" ;;
    redisshake) migrate_redisshake "$@" ;;
    *) usage >&2; die "unknown strategy: ${strategy:-<none>}" ;;
  esac
}
