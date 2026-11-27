# Redis OSS 7.2 to Valkey migration lab

Runnable lab for `content/16-migrate-redis-oss-to-valkey` in the workshop guide.
It migrates a Redis OSS 7.2 deployment to Valkey 7.2, 8.0, 8.1, 9.0, 9.1 or 9.2
with five methods, and verifies every key afterwards: type, TTL, the full value,
and stream consumer groups.

Requirements: Docker (or a Docker-compatible CLI), `openssl` and Python 3 on the
host. Nothing else is installed: every server and tool is an Alpine container on
a private Docker network, and no port is published on the host.

## Quick start

```bash
export TOPOLOGY=standalone TLS=off ACL=off VALKEY_VERSION=9.2
./lab.sh up                      # Redis OSS 7.2 source + empty Valkey nodes
./lab.sh load mixed --keys 20000 # strings, hashes, lists, sets, sorted sets, streams
./lab.sh migrate native          # replicate, verify, cut over
./lab.sh status
./lab.sh down
```

| Variable | Values |
|---|---|
| `TOPOLOGY` | `standalone`, `sentinel`, `cluster` |
| `TLS` | `off`, `on` (private CA in `.runtime/certs`) |
| `ACL` | `off` (`requirepass`), `on` (`users.acl`, default user disabled) |
| `VALKEY_VERSION` | `7.2`, `8.0`, `8.1`, `9.0`, `9.1`, `9.2` |

## Strategies

| Command | Method |
|---|---|
| `./lab.sh migrate native` | standalone `REPLICAOF`; Sentinel replicas + `SENTINEL FAILOVER` + in-place Sentinel swap; Cluster replicas + `CLUSTER FAILOVER` + `del-node` |
| `./lab.sh migrate rdb` | `BGSAVE` + copy `dump.rdb` (Cluster: RedisShake rdb reader per shard) |
| `MODE=scan\|live STRUCT=on\|off MEM_LIMIT=<size> ./lab.sh migrate riot` | RIOT `v4.0.4` `replicate` |
| `READER=sync\|scan\|rdb KSN=on\|off ./lab.sh migrate redisshake` | RedisShake `4.9.0` |

Other commands: `./lab.sh live <strategy> <ops/s> <seconds>` (migrate during a
write load), `./lab.sh load big --elements N`, `./lab.sh slowlog`, `./lab.sh verify`.

## Images

| Role | Image |
|---|---|
| Source | `redis:7.2-alpine` |
| Target | `valkey/valkey:<VALKEY_VERSION>-alpine` |
| CLI | `valkey/valkey:9.2-alpine` (`valkey-cli`) |
| Tools | `riotx/riot:v4.0.4`, `ghcr.io/tair-opensource/redisshake:4.9.0`, `python:3.13-alpine` |

## Files

| Path | Purpose |
|---|---|
| `lab.sh` | entry point |
| `lib/common.sh` | scenario, images, credentials, `valkey-cli` wrapper |
| `lib/config.sh` | TLS material, ACL users, node and Sentinel configuration |
| `lib/topology.sh` | start, wire and inspect the source and target |
| `lib/strategies.sh` | the migration methods |
| `tools/resp.py` | standard-library RESP2 client (TLS, ACL, Cluster routing) |
| `tools/generate.py`, `tools/writes.py` | test data and sustained write load |
| `tools/verify.py` | full key-by-key comparison |
| `matrix.sh`, `tools/summarize.py` | every strategy × topology × TLS × ACL × version |

## Credentials

`lab.sh` generates every password into `.runtime/secrets.env` (mode `0600`, ignored
by git) and never prints it. `valkey-cli` receives it through `VALKEYCLI_AUTH`;
RIOT and RedisShake read it from `0600` files mounted read-only. RIOT prints a URI
in full, password included, when it cannot parse it. `./lab.sh down` keeps
`.runtime/`; delete it to rotate the passwords and the CA.

## Compatibility matrix

```bash
./matrix.sh --parallel 8        # 576 runs; results/matrix.csv and results/summary.md
./matrix.sh --topologies cluster --versions "8.1 9.2" --strategies "native shake-sync"
```

Each run uses its own Docker network (`mlab-<slot>`); containers are named
`<network>-<node>` and answer to `<node>` on that network. Don't edit `lab.sh`
while the matrix runs: bash reads scripts as it executes them.
