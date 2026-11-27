#!/usr/bin/env bash
# Run every migration strategy across topologies, TLS, ACL and Valkey versions,
# each in its own lab network, and write results/matrix.csv and results/summary.md.
#
#   ./matrix.sh                         the full matrix (576 runs)
#   ./matrix.sh --parallel 6 --keys 20000
#   ./matrix.sh --topologies cluster --versions "8.1 9.2" --strategies "native riot"
#   ./matrix.sh --jobs reruns.txt --out results-rerun   # one "topology tls acl version strategy" per line
#
# Strategy variants:
#   native       replication + failover (lab.sh migrate native)
#   rdb          BGSAVE + copy (cluster: RedisShake rdb reader)
#   riot         RIOT scan, DUMP/RESTORE
#   riot-struct  RIOT scan, --struct (native commands per type)
#   riot-live    RIOT live (scan + keyspace notifications)
#   shake-sync   RedisShake sync reader (PSYNC)
#   shake-scan   RedisShake scan reader (SCAN + DUMP/RESTORE)
#   shake-rdb    RedisShake rdb reader (BGSAVE file)

set -Eeuo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOPOLOGIES="standalone sentinel cluster"
TLS_VALUES="off on"
ACL_VALUES="off on"
VERSIONS="7.2 8.0 8.1 9.0 9.1 9.2"
STRATEGIES="native rdb riot riot-struct riot-live shake-sync shake-scan shake-rdb"
KEYS=20000
PARALLEL=6
OUT="$ROOT/results"
JOBS_FILE=""

while [ $# -gt 0 ]; do
  case "$1" in
    --topologies) TOPOLOGIES=$2; shift 2 ;;
    --tls) TLS_VALUES=$2; shift 2 ;;
    --acl) ACL_VALUES=$2; shift 2 ;;
    --versions) VERSIONS=$2; shift 2 ;;
    --strategies) STRATEGIES=$2; shift 2 ;;
    --keys) KEYS=$2; shift 2 ;;
    --parallel) PARALLEL=$2; shift 2 ;;
    --out) OUT=$2; shift 2 ;;
    --jobs) JOBS_FILE=$2; shift 2 ;;
    -h|--help) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

# run_one <slot> <topology> <tls> <acl> <version> <strategy>: one isolated run.
run_one() {
  local slot=$1 topology=$2 tls=$3 acl=$4 version=$5 strategy=$6
  local name="${topology}-tls-${tls}-acl-${acl}-valkey-${version}-${strategy}"
  local log="$OUT/logs/${name}.log" started result
  export NETWORK="mlab-${slot}" TOPOLOGY=$topology TLS=$tls ACL=$acl VALKEY_VERSION=$version
  unset MODE STRUCT READER KSN
  case "$strategy" in
    native) set -- native ;;
    rdb) set -- rdb ;;
    riot) export MODE=scan; set -- riot ;;
    riot-struct) export MODE=scan STRUCT=on; set -- riot ;;
    riot-live) export MODE=live IDLE_TIMEOUT=10; set -- riot ;;
    shake-sync) export READER=sync; set -- redisshake ;;
    shake-scan) export READER=scan; set -- redisshake ;;
    shake-rdb) export READER=rdb; set -- redisshake ;;
  esac
  started=$(date +%s)
  {
    "$ROOT/lab.sh" down
    "$ROOT/lab.sh" up && "$ROOT/lab.sh" load mixed --keys "$KEYS" && "$ROOT/lab.sh" migrate "$@"
  } >"$log" 2>&1 && result=MATCH || result=FAIL
  # A verification that ran and found differences is a MISMATCH, not a failure to run.
  if [ "$result" = FAIL ] && grep -q '^RESULT: MISMATCH' "$log"; then
    result=MISMATCH
  fi
  if [ "$result" != MATCH ]; then
    # Keep the server side of a failure: the containers are removed next.
    local container
    for container in $(docker ps -a --filter "label=valkey-migration-lab=${NETWORK}" --format '{{.Names}}'); do
      printf '\n=== docker logs --tail 40 %s\n' "$container"
      docker logs --tail 40 "$container" 2>&1
    done >>"$log"
  fi
  "$ROOT/lab.sh" down >/dev/null 2>&1 || true
  printf '%s,%s,%s,%s,%s,%s,%s\n' "$topology" "$tls" "$acl" "$version" "$strategy" "$result" \
    "$(( $(date +%s) - started ))" >>"$OUT/matrix.csv"
  printf '%-70s %s\n' "$name" "$result"
}
export -f run_one
export ROOT OUT KEYS

mkdir -p "$OUT/logs"
printf 'topology,tls,acl,valkey,strategy,result,seconds\n' >"$OUT/matrix.csv"
"$ROOT/lab.sh" init

# One line per run; xargs keeps PARALLEL runs going, each on its own network slot.
jobs=()
if [ -n "$JOBS_FILE" ]; then
  while read -r line; do
    [ -n "$line" ] && jobs+=("$line")
  done <"$JOBS_FILE"
else
for topology in $TOPOLOGIES; do
  for tls in $TLS_VALUES; do
    for acl in $ACL_VALUES; do
      for version in $VERSIONS; do
        for strategy in $STRATEGIES; do
          jobs+=("$topology $tls $acl $version $strategy")
        done
      done
    done
  done
done
fi
echo "Running ${#jobs[@]} migrations, ${PARALLEL} at a time; logs in ${OUT}/logs"
# shellcheck disable=SC2016 # $0..$5 are expanded by the inner bash, per job
printf '%s\n' "${jobs[@]}" | awk -v p="$PARALLEL" '{ print (NR - 1) % p + 1, $0 }' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'flock "$OUT/.slot-$0" bash -c "run_one $0 $1 $2 $3 $4 $5"'

python3 "$ROOT/tools/summarize.py" "$OUT/matrix.csv" >"$OUT/summary.md"
echo "Summary: $OUT/summary.md"
