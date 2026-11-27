#!/usr/bin/env bash
# Shared settings and helpers for the Redis OSS to Valkey migration lab.
# Sourced by lab.sh; every value can be overridden from the environment.
# shellcheck disable=SC2034  # variables are used by the files that source this one

LAB_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
RUNTIME_DIR=${RUNTIME_DIR:-"$LAB_DIR/.runtime"}
SECRETS_FILE="$RUNTIME_DIR/secrets.env"

# --- Scenario ------------------------------------------------------------------
TOPOLOGY=${TOPOLOGY:-standalone}          # standalone | sentinel | cluster
TLS=${TLS:-off}                           # on | off
ACL=${ACL:-off}                           # on | off (off = requirepass on the default user)
REDIS_VERSION=${REDIS_VERSION:-7.2}       # last BSD-licensed Redis OSS line
VALKEY_VERSION=${VALKEY_VERSION:-9.2}     # 7.2 | 8.0 | 8.1 | 9.0 | 9.1 | 9.2

# --- Images (all Alpine) -------------------------------------------------------
REDIS_IMAGE=${REDIS_IMAGE:-"redis:${REDIS_VERSION}-alpine"}
VALKEY_IMAGE=${VALKEY_IMAGE:-"valkey/valkey:${VALKEY_VERSION}-alpine"}
# valkey-cli from the newest Valkey talks to every Redis 7.2 and Valkey node.
CLI_IMAGE=${CLI_IMAGE:-"valkey/valkey:9.2-alpine"}
PYTHON_IMAGE=${PYTHON_IMAGE:-"python:3.13-alpine"}
# RIOT tag used by the original ElastiCache migration workshop.
RIOT_IMAGE=${RIOT_IMAGE:-"riotx/riot:v4.0.4"}
REDISSHAKE_IMAGE=${REDISSHAKE_IMAGE:-"ghcr.io/tair-opensource/redisshake:4.9.0"}

# Each lab runs on its own network; set NETWORK to run several labs in parallel.
NETWORK=${NETWORK:-migration-lab}
# Per-lab working files; secrets and certificates are shared by every lab.
NODES_DIR="$RUNTIME_DIR/$NETWORK/nodes"
TOOLS_DIR="$RUNTIME_DIR/$NETWORK/tools"
PORT=6379
SENTINEL_PORT=26379
MASTER_NAME=mymaster
LABEL="valkey-migration-lab=${NETWORK}"

log() { printf '[lab] %s\n' "$*" >&2; }
die() { printf '[lab] ERROR: %s\n' "$*" >&2; exit 1; }

validate_scenario() {
  case "$TOPOLOGY" in standalone|sentinel|cluster) ;; *) die "TOPOLOGY must be standalone, sentinel or cluster" ;; esac
  case "$TLS" in on|off) ;; *) die "TLS must be on or off" ;; esac
  case "$ACL" in on|off) ;; *) die "ACL must be on or off" ;; esac
  case "$VALKEY_VERSION" in 7.2|8.0|8.1|9.0|9.1|9.2) ;; *) die "VALKEY_VERSION must be 7.2, 8.0, 8.1, 9.0, 9.1 or 9.2" ;; esac
}

# Node names per topology. Sources run Redis OSS, targets run Valkey.
source_nodes() {
  case "$TOPOLOGY" in
    standalone) echo redis-1 ;;
    sentinel) echo redis-1 redis-2 ;;
    cluster) echo redis-1 redis-2 redis-3 redis-4 redis-5 redis-6 ;;
  esac
}
target_nodes() {
  case "$TOPOLOGY" in
    standalone) echo valkey-1 ;;
    sentinel) echo valkey-1 valkey-2 ;;
    cluster) echo valkey-1 valkey-2 valkey-3 valkey-4 valkey-5 valkey-6 ;;
  esac
}
source_sentinels() { [ "$TOPOLOGY" = sentinel ] && echo redis-sentinel-1 redis-sentinel-2 redis-sentinel-3; }
target_sentinels() { [ "$TOPOLOGY" = sentinel ] && echo valkey-sentinel-1 valkey-sentinel-2 valkey-sentinel-3; }

# --- Credentials ---------------------------------------------------------------
# Generated once into .runtime/secrets.env (0600) and never printed.
ensure_secrets() {
  mkdir -p "$RUNTIME_DIR"
  chmod 0700 "$RUNTIME_DIR"
  if [ ! -s "$SECRETS_FILE" ]; then
    umask 077
    {
      printf 'DEFAULT_PASSWORD=%s\n' "$(openssl rand -hex 24)"
      printf 'ADMIN_PASSWORD=%s\n' "$(openssl rand -hex 24)"
      printf 'REPLICATOR_PASSWORD=%s\n' "$(openssl rand -hex 24)"
      printf 'MIGRATOR_PASSWORD=%s\n' "$(openssl rand -hex 24)"
      printf 'SENTINEL_PASSWORD=%s\n' "$(openssl rand -hex 24)"
      printf 'APP_PASSWORD=%s\n' "$(openssl rand -hex 24)"
    } >"$SECRETS_FILE"
  fi
  # shellcheck disable=SC1090
  . "$SECRETS_FILE"
}

# The identity a client uses: admin user with ACLs, default user without.
client_user() { if [ "$ACL" = on ]; then echo admin; else echo default; fi; }
client_password() { if [ "$ACL" = on ]; then echo "$ADMIN_PASSWORD"; else echo "$DEFAULT_PASSWORD"; fi; }
# The identity the migration tools use.
migrator_user() { if [ "$ACL" = on ]; then echo migrator; else echo default; fi; }
migrator_password() { if [ "$ACL" = on ]; then echo "$MIGRATOR_PASSWORD"; else echo "$DEFAULT_PASSWORD"; fi; }

# --- Docker helpers ------------------------------------------------------------
ensure_network() {
  docker network inspect "$NETWORK" >/dev/null 2>&1 \
    || docker network create --label "$LABEL" "$NETWORK" >/dev/null
}

# Containers are named <network>-<node>; on the lab network each one answers to
# its node name (redis-1, valkey-1, ...), which the TLS certificate covers.
cname() { printf '%s-%s' "$NETWORK" "$1"; }
node_ip() { docker inspect -f "{{(index .NetworkSettings.Networks \"$NETWORK\").IPAddress}}" "$(cname "$1")"; }
node_exists() { docker inspect "$(cname "$1")" >/dev/null 2>&1; }

# cli <node> [valkey-cli args...]: run valkey-cli on the lab network as the admin
# identity, with TLS when enabled. The password travels in VALKEYCLI_AUTH, never
# on the command line.
cli() {
  local node=$1
  shift
  local tls_args=()
  [ "$TLS" = on ] && tls_args=(--tls --cacert /certs/ca.crt)
  local user_args=()
  [ "$ACL" = on ] && user_args=(--user "$(client_user)")
  docker run --rm -i --network "$NETWORK" \
    -v "$RUNTIME_DIR/certs:/certs:ro" \
    -e VALKEYCLI_AUTH="$(client_password)" \
    "$CLI_IMAGE" valkey-cli -h "$node" -p "$PORT" "${tls_args[@]}" "${user_args[@]}" --no-auth-warning "$@"
}

# sentinel_cli <sentinel> [args...]: the sentinels use the sentinel password.
sentinel_cli() {
  local node=$1
  shift
  local tls_args=()
  [ "$TLS" = on ] && tls_args=(--tls --cacert /certs/ca.crt)
  docker run --rm -i --network "$NETWORK" \
    -v "$RUNTIME_DIR/certs:/certs:ro" \
    -e VALKEYCLI_AUTH="$SENTINEL_PASSWORD" \
    "$CLI_IMAGE" valkey-cli -h "$node" -p "$SENTINEL_PORT" "${tls_args[@]}" --no-auth-warning "$@"
}

info_field() { cli "$1" INFO "$2" | tr -d '\r' | sed -n "s/^$3://p"; }

# wait_until <seconds> <description> <command...>
wait_until() {
  local timeout=$1 what=$2 waited=0
  shift 2
  until "$@" >/dev/null 2>&1; do
    [ "$waited" -ge "$timeout" ] && die "timed out after ${timeout}s waiting for ${what}"
    sleep 1
    waited=$((waited + 1))
  done
}

# python_tool <script> [args...]: the stdlib-only tools in tools/, run in
# python:3.13-alpine on the lab network with the scenario in the environment.
python_tool() {
  local script=$1
  shift
  docker run --rm -i --network "$NETWORK" \
    -v "$LAB_DIR/tools:/tools:ro" \
    -v "$RUNTIME_DIR/certs:/certs:ro" \
    -e TOPOLOGY -e TLS -e ACL \
    -e LAB_USER="$(client_user)" -e LAB_PASSWORD="$(client_password)" \
    -e PYTHONUNBUFFERED=1 \
    "$PYTHON_IMAGE" python "/tools/$script" "$@"
}
