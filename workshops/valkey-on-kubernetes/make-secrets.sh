#!/usr/bin/env bash
# Create the two Secrets the valkey-prod Helm release reads, without printing any password:
#   valkey-users  one random password per ACL user (default, replicator, app)
#   valkey-tls    a private CA and a server certificate for the release's service names
set -euo pipefail
cd "$(dirname "$0")"
NAMESPACE=${NAMESPACE:-valkey-helm}
RELEASE=${RELEASE:-valkey-prod}
DIR=.runtime/tls
mkdir -p "$DIR" && chmod 700 .runtime "$DIR"

kubectl get namespace "$NAMESPACE" > /dev/null 2>&1 || kubectl create namespace "$NAMESPACE"

# Passwords go from openssl into files, and from the files into the Secret.
umask 077
for user in default replicator app; do
  [ -s ".runtime/$user.password" ] || openssl rand -base64 24 | tr -d '\n' > ".runtime/$user.password"
done
kubectl create secret generic valkey-users -n "$NAMESPACE" \
  --from-file=default=.runtime/default.password \
  --from-file=replicator=.runtime/replicator.password \
  --from-file=app=.runtime/app.password \
  --dry-run=client -o yaml | kubectl apply -f -

# One certificate for every name a client or replica uses: the services and each pod behind the headless service.
if [ ! -s "$DIR/server.crt" ]; then
  openssl req -x509 -new -nodes -newkey rsa:2048 -days 30 -subj "/CN=valkey-lab-ca" \
    -keyout "$DIR/ca.key" -out "$DIR/ca.crt" 2> /dev/null
  openssl req -new -nodes -newkey rsa:2048 -subj "/CN=$RELEASE" \
    -keyout "$DIR/server.key" -out "$DIR/server.csr" 2> /dev/null
  printf 'subjectAltName=DNS:%s,DNS:%s.%s.svc.cluster.local,DNS:%s-read.%s.svc.cluster.local,DNS:*.%s-headless.%s.svc.cluster.local,DNS:localhost,IP:127.0.0.1\n' \
    "$RELEASE" "$RELEASE" "$NAMESPACE" "$RELEASE" "$NAMESPACE" "$RELEASE" "$NAMESPACE" > "$DIR/san.ext"
  openssl x509 -req -in "$DIR/server.csr" -CA "$DIR/ca.crt" -CAkey "$DIR/ca.key" -CAcreateserial \
    -days 30 -extfile "$DIR/san.ext" -out "$DIR/server.crt" 2> /dev/null
fi
kubectl create secret generic valkey-tls -n "$NAMESPACE" \
  --from-file=server.crt="$DIR/server.crt" --from-file=server.key="$DIR/server.key" --from-file=ca.crt="$DIR/ca.crt" \
  --dry-run=client -o yaml | kubectl apply -f -
