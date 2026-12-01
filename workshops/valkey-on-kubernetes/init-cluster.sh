#!/usr/bin/env bash
# Join the six StatefulSet pods into one Valkey Cluster: three primaries, one replica each.
# Run once, after `kubectl rollout status statefulset/valkey -n valkey-demo` reports every pod ready.
set -euo pipefail
NAMESPACE=${NAMESPACE:-valkey-demo}

# valkey-cli --cluster create takes IP:port pairs, so collect each pod's IP.
nodes=()
for i in 0 1 2 3 4 5; do
  nodes+=("$(kubectl get pod "valkey-$i" -n "$NAMESPACE" -o jsonpath='{.status.podIP}'):6379")
done
echo "nodes: ${nodes[*]}"

kubectl exec -n "$NAMESPACE" valkey-0 -- valkey-cli --cluster create "${nodes[@]}" --cluster-replicas 1 --cluster-yes

# The nodes agree on the slots within a few seconds of the last MEET.
for _ in $(seq 1 30); do
  if kubectl exec -n "$NAMESPACE" valkey-0 -- valkey-cli CLUSTER INFO | grep -q '^cluster_state:ok'; then
    echo "cluster_state:ok"
    exit 0
  fi
  sleep 1
done
echo "the cluster did not reach cluster_state:ok" >&2
exit 1
