# Valkey on Kubernetes: a StatefulSet, the Helm chart and the operator

Files for the guide's Kubernetes module (`content/15-valkey-on-kubernetes`). Every
step runs on a local [kind](https://kind.sigs.k8s.io/) cluster named
`valkey-demo`, so nothing leaves the machine. The guide runs the commands from
this folder.

Required: Docker, kind, kubectl, Helm 3 and openssl. The workshop instance has
all of them.

```bash
kind create cluster --name valkey-demo --wait 120s
./headlamp.sh start        # Headlamp on 127.0.0.1:8087
```

On the workshop instance, open `/absproxy/8087/` after your `.cloudfront.net`
address. On your own machine, open `http://127.0.0.1:8087/absproxy/8087/`.

| Path | What it does |
| --- | --- |
| `headlamp.sh` | start or stop Headlamp v0.46.0, the Kubernetes web UI, on the kind Docker network |
| `manifests/valkey.conf` | the node configuration, mounted from a ConfigMap |
| `manifests/service.yaml` | the headless Service that gives each pod a stable DNS name |
| `manifests/statefulset.yaml` | six Valkey 9.2 pods, each with its own PersistentVolumeClaim |
| `manifests/pdb.yaml` | a PodDisruptionBudget: at most one pod down at a time |
| `init-cluster.sh` | join the six pods into a Valkey Cluster: three primaries, one replica each |
| `fetch-chart.sh` | download a pinned chart with `helm pull`, retry, and check its SHA-256 |
| `helm/values-dev.yaml` | values for the `valkey/valkey` chart: one pod, no persistence, no password |
| `helm/values-prod.yaml` | values for the chart: three replicas, persistence, ACL users and TLS |
| `make-secrets.sh` | create the `valkey-users` and `valkey-tls` Secrets that `values-prod.yaml` reads |
| `operator/valkeycluster.yaml` | a `ValkeyCluster` for the Valkey operator: 3 shards, 1 replica each, user `app` |
| `operator/create-users-secret.sh` | create the namespace and the Secret with the `app` user's password |
| `operator/vk.sh` | run `valkey-cli -c` on a node of that cluster as `app`, password on standard input |

## Versions

| Component | Version |
| --- | --- |
| Valkey image | `valkey/valkey:9.2-alpine` |
| Helm chart `valkey/valkey` | 1.0.0, from `https://valkey.io/valkey-helm/` |
| Helm chart `valkey/valkey-operator` | 0.10.1 (operator v0.10.0) |
| Headlamp | v0.46.0 |

`fetch-chart.sh` pulls each chart into a local `.tgz` and checks it against the
SHA-256 in the repository index; the guide installs from that file. GitHub
release downloads sometimes fail with status 618, so the script tries 5 times.

The operator is before 1.0 and its API is `valkey.io/v1alpha1`: use it to learn,
not in production.

## Secrets

Passwords, the CA key and Headlamp's kubeconfig are written to `.runtime/` with
mode 0600 and never printed; `.runtime/` and `*.tgz` are in `.gitignore`. The
StatefulSet in `manifests/` has no password: its Service is cluster-internal,
and it exists to show the building blocks. `values-prod.yaml` and the operator
cluster show the authenticated setup.

## Clean up

```bash
./headlamp.sh stop
kind delete cluster --name valkey-demo
rm -rf .runtime *.tgz
```
