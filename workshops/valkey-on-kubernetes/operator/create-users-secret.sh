#!/usr/bin/env bash
# Create the namespace and the Secret with the app user's password for the ValkeyCluster "shop",
# without printing the password. The password stays in ../.runtime/app-cluster.password (mode 0600).
set -euo pipefail
cd "$(dirname "$0")/.."
NAMESPACE=${NAMESPACE:-valkey-operator-demo}
mkdir -p .runtime && chmod 700 .runtime
umask 077
[ -s .runtime/app-cluster.password ] || openssl rand -base64 24 | tr -d '\n' > .runtime/app-cluster.password
kubectl get namespace "$NAMESPACE" > /dev/null 2>&1 || kubectl create namespace "$NAMESPACE"
kubectl create secret generic valkey-cluster-users -n "$NAMESPACE" \
  --from-file=app=.runtime/app-cluster.password --dry-run=client -o yaml | kubectl apply -f -
