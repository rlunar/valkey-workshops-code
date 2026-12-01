#!/usr/bin/env bash
# Start or stop Headlamp, the Kubernetes web UI, for the kind cluster valkey-demo.
#
#   ./headlamp.sh start   then open /absproxy/8087/ after your .cloudfront.net address
#   ./headlamp.sh stop
#
# Headlamp runs on the kind Docker network so it reaches the API server by its
# internal name, and is published on 127.0.0.1:8087 only; code-server's
# password-protected proxy is the only way in. The kubeconfig it reads grants
# cluster-admin on this lab cluster, so it stays in .runtime/ with mode 0600.
set -euo pipefail
cd "$(dirname "$0")"
IMAGE=ghcr.io/headlamp-k8s/headlamp:v0.46.0
NAME=headlamp
PORT=${HEADLAMP_PORT:-8087}

case "${1:-start}" in
  start)
    mkdir -p .runtime && chmod 700 .runtime
    (umask 077 && kind get kubeconfig --name valkey-demo --internal > .runtime/kubeconfig)
    docker rm -f "$NAME" > /dev/null 2>&1 || true
    docker run -d --name "$NAME" --network kind --user "$(id -u):$(id -g)" \
      -p "127.0.0.1:${PORT}:4466" -v "$PWD/.runtime/kubeconfig:/kube/config:ro" \
      "$IMAGE" -kubeconfig /kube/config -base-url "/absproxy/${PORT}" -enable-helm > /dev/null
    for _ in $(seq 1 30); do
      curl -sf -o /dev/null "http://127.0.0.1:${PORT}/absproxy/${PORT}/" && { echo "Headlamp ready: /absproxy/${PORT}/"; exit 0; }
      sleep 1
    done
    echo "Headlamp did not start; see: docker logs $NAME" >&2
    exit 1
    ;;
  stop)
    docker rm -f "$NAME" > /dev/null 2>&1 || true
    echo "Headlamp stopped"
    ;;
  *)
    echo "usage: $0 start|stop" >&2
    exit 2
    ;;
esac
