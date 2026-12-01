#!/usr/bin/env bash
# Run valkey-cli in cluster mode on a node of the ValkeyCluster "shop", as the user app.
#
#   operator/vk.sh [--pod <pod>] <command> [arguments...]
#
# The password goes to the pod on standard input, never on a command line.
set -euo pipefail
cd "$(dirname "$0")/.."
NAMESPACE=${NAMESPACE:-valkey-operator-demo}
POD=valkey-shop-0-0-0
if [ "${1:-}" = "--pod" ]; then POD=$2; shift 2; fi
kubectl exec -i -n "$NAMESPACE" "$POD" -c server -- \
  sh -c 'read -r VALKEYCLI_AUTH; export VALKEYCLI_AUTH; exec valkey-cli -c --no-auth-warning --user app "$@"' valkey-cli "$@" \
  < .runtime/app-cluster.password
