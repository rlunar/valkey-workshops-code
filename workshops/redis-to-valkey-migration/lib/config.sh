#!/usr/bin/env bash
# Render TLS material, ACL files and per-node configuration for the lab.
# Sourced by lab.sh after lib/common.sh.

CERT_DIR() { echo "$RUNTIME_DIR/certs"; }

# One private CA and one server certificate whose SANs cover every lab host
# name. tls-auth-clients is "optional", so clients only need the CA.
ensure_certs() {
  local dir
  dir=$(CERT_DIR)
  [ -s "$dir/server.crt" ] && return 0
  mkdir -p "$dir"
  local sans="DNS:localhost,IP:127.0.0.1"
  local n
  for n in redis-1 redis-2 redis-3 redis-4 redis-5 redis-6 valkey-1 valkey-2 valkey-3 valkey-4 valkey-5 valkey-6 \
    redis-sentinel-1 redis-sentinel-2 redis-sentinel-3 valkey-sentinel-1 valkey-sentinel-2 valkey-sentinel-3; do
    sans="$sans,DNS:$n"
  done
  (
    cd "$dir" || exit 1
    umask 077
    # Strict X.509 (Python 3.13+, current OpenSSL): CA constraints, key usage
    # and key identifiers on both certificates.
    openssl req -x509 -newkey rsa:3072 -nodes -days 30 -subj "/CN=Valkey migration lab CA" \
      -addext "basicConstraints=critical,CA:TRUE" \
      -addext "keyUsage=critical,keyCertSign,cRLSign" \
      -addext "subjectKeyIdentifier=hash" \
      -keyout ca.key -out ca.crt 2>/dev/null
    openssl req -newkey rsa:3072 -nodes -subj "/CN=migration-lab" -keyout server.key -out server.csr 2>/dev/null
    printf '%s\n' "subjectAltName=${sans}" \
      "basicConstraints=CA:FALSE" \
      "keyUsage=critical,digitalSignature,keyEncipherment" \
      "extendedKeyUsage=serverAuth,clientAuth" \
      "subjectKeyIdentifier=hash" \
      "authorityKeyIdentifier=keyid,issuer" >server.ext
    openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 30 \
      -extfile server.ext -out server.crt 2>/dev/null
    rm -f server.csr server.ext ca.srl
    # The CA certificate is public; tools mount it read-only.
    chmod 0644 ca.crt
  )
  log "Generated a lab CA and server certificate in ${dir}"
}

# ACL users shared by every Redis and Valkey node (ACL=on only).
# - admin: operators and the lab tools.
# - replicator: what a replica needs to sync from its primary.
# - migrator: RIOT and RedisShake. Full key access on both sides, plus the
#   replication commands RedisShake's sync reader uses; no server shutdown,
#   no FLUSHALL/FLUSHDB, no DEBUG.
# - sentinel: the documented minimum for Sentinel monitoring and failover.
# - app: a typical application user.
render_acl() {
  cat <<EOF
user default off
user admin on >${ADMIN_PASSWORD} ~* &* +@all
user replicator on >${REPLICATOR_PASSWORD} +psync +replconf +ping
user migrator on >${MIGRATOR_PASSWORD} ~* &* +@all -shutdown -flushall -flushdb -debug
user sentinel on >${SENTINEL_PASSWORD} allchannels +multi +slaveof +replicaof +ping +exec +subscribe +config|rewrite +role +publish +info +client|setname +client|kill +script|kill
user app on >${APP_PASSWORD} ~* &* +@all -@dangerous
EOF
}

# render_node_conf <node>: redis.conf / valkey.conf for one data node.
render_node_conf() {
  local node=$1
  cat <<EOF
# ${node} (${TOPOLOGY}, TLS=${TLS}, ACL=${ACL})
bind 0.0.0.0
protected-mode no
dir /data
save ""
appendonly no
# Full syncs stream the RDB over the socket instead of through the disk.
repl-diskless-sync yes
# Large collections and sustained writes need room on the replication link.
repl-backlog-size 256mb
client-output-buffer-limit replica 1gb 512mb 120
# Record every command slower than 10 ms (./lab.sh slowlog).
slowlog-log-slower-than 10000
slowlog-max-len 1024
EOF
  if [ "$TLS" = on ]; then
    cat <<EOF
port 0
tls-port ${PORT}
tls-cert-file /data/tls/server.crt
tls-key-file /data/tls/server.key
tls-ca-cert-file /data/tls/ca.crt
tls-auth-clients optional
tls-replication yes
EOF
    [ "$TOPOLOGY" = cluster ] && echo "tls-cluster yes"
  else
    echo "port ${PORT}"
  fi
  if [ "$ACL" = on ]; then
    cat <<EOF
aclfile /data/users.acl
masteruser replicator
masterauth ${REPLICATOR_PASSWORD}
EOF
  else
    cat <<EOF
requirepass ${DEFAULT_PASSWORD}
masterauth ${DEFAULT_PASSWORD}
EOF
  fi
  if [ "$TOPOLOGY" = cluster ]; then
    cat <<EOF
cluster-enabled yes
cluster-config-file /data/nodes.conf
cluster-node-timeout 5000
# Redirects and CLUSTER SLOTS return host names, which the TLS certificate covers.
cluster-announce-hostname ${node}
cluster-preferred-endpoint-type hostname
EOF
  fi
}

# render_sentinel_conf <primary-ip>: one Sentinel monitoring the primary.
render_sentinel_conf() {
  local primary=$1
  cat <<EOF
bind 0.0.0.0
protected-mode no
dir /data
EOF
  if [ "$TLS" = on ]; then
    cat <<EOF
port 0
tls-port ${SENTINEL_PORT}
tls-cert-file /data/tls/server.crt
tls-key-file /data/tls/server.key
tls-ca-cert-file /data/tls/ca.crt
tls-auth-clients optional
tls-replication yes
EOF
  else
    echo "port ${SENTINEL_PORT}"
  fi
  cat <<EOF
requirepass ${SENTINEL_PASSWORD}
sentinel sentinel-pass ${SENTINEL_PASSWORD}
sentinel monitor ${MASTER_NAME} ${primary} ${PORT} 2
sentinel down-after-milliseconds ${MASTER_NAME} 5000
sentinel failover-timeout ${MASTER_NAME} 30000
sentinel parallel-syncs ${MASTER_NAME} 1
EOF
  if [ "$ACL" = on ]; then
    cat <<EOF
sentinel auth-user ${MASTER_NAME} sentinel
sentinel auth-pass ${MASTER_NAME} ${SENTINEL_PASSWORD}
EOF
  else
    echo "sentinel auth-pass ${MASTER_NAME} ${DEFAULT_PASSWORD}"
  fi
}

# stage_node <node> <conf-text>: write a node's /data contents to a staging dir.
stage_node() {
  local node=$1 conf=$2 dir="$NODES_DIR/$1"
  rm -rf "$dir"
  mkdir -p "$dir/tls"
  umask 077
  printf '%s\n' "$conf" >"$dir/node.conf"
  [ "$ACL" = on ] && render_acl >"$dir/users.acl"
  if [ "$TLS" = on ]; then
    cp "$(CERT_DIR)/ca.crt" "$(CERT_DIR)/server.crt" "$(CERT_DIR)/server.key" "$dir/tls/"
  fi
  echo "$dir"
}

# start_server <node> <image> <server-binary> [extra args...]: create the
# container, copy its staged files into /data, then start it. The image
# entrypoint chowns /data and drops to the redis or valkey user.
start_server() {
  local node=$1 image=$2 binary=$3
  shift 3
  local dir="$NODES_DIR/$node"
  docker rm -f "$(cname "$node")" >/dev/null 2>&1 || true
  docker volume rm "${NETWORK}-${node}" >/dev/null 2>&1 || true
  docker volume create --label "$LABEL" "${NETWORK}-${node}" >/dev/null
  docker create --name "$(cname "$node")" --hostname "$node" --network "$NETWORK" --network-alias "$node" \
    --label "$LABEL" -v "${NETWORK}-${node}:/data" \
    "$image" "$binary" /data/node.conf "$@" >/dev/null
  docker cp "$dir/." "$(cname "$node"):/data/" >/dev/null
  docker start "$(cname "$node")" >/dev/null
}
