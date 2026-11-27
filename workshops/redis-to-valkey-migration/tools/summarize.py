"""Turn results/matrix.csv into a Markdown summary.

Usage: python summarize.py results/matrix.csv > results/summary.md
"""

from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path

STRATEGY_ORDER = ["native", "rdb", "riot", "riot-struct", "riot-live", "shake-sync", "shake-scan", "shake-rdb"]
VERSION_ORDER = ["7.2", "8.0", "8.1", "9.0", "9.1", "9.2"]


def cause(log: Path) -> str:
    """The most useful line of a failed run's log."""
    if not log.exists():
        return "no log"
    lines = log.read_text(errors="replace").splitlines()
    for marker in ("problems:", "ERROR", "panic", "Exception", "error"):
        for line in lines:
            if marker in line:
                return line.strip()[:160]
    return (lines[-1].strip() if lines else "empty log")[:160]


def main() -> None:
    path = Path(sys.argv[1])
    rows = list(csv.DictReader(path.open()))
    strategies = [s for s in STRATEGY_ORDER if any(r["strategy"] == s for r in rows)]
    versions = [v for v in VERSION_ORDER if any(r["valkey"] == v for r in rows)]
    passed = sum(r["result"] == "MATCH" for r in rows)
    print("# Redis OSS 7.2 to Valkey migration matrix\n")
    print(f"{passed} of {len(rows)} runs matched every key (type, TTL, value, stream groups).\n")

    print("## By strategy and Valkey version\n")
    print("Each cell: runs that matched / runs, across topologies, TLS and ACL.\n")
    print("| Strategy | " + " | ".join(versions) + " |")
    print("|---|" + "---|" * len(versions))
    cells = defaultdict(lambda: [0, 0])
    for r in rows:
        cell = cells[(r["strategy"], r["valkey"])]
        cell[1] += 1
        cell[0] += r["result"] == "MATCH"
    for s in strategies:
        print(f"| {s} | " + " | ".join(f"{cells[(s, v)][0]}/{cells[(s, v)][1]}" for v in versions) + " |")

    print("\n## By topology, TLS and ACL\n")
    print("Each cell: Valkey versions that matched / versions run.\n")
    print("| Topology | TLS | ACL | " + " | ".join(strategies) + " |")
    print("|---|---|---|" + "---|" * len(strategies))
    groups = defaultdict(lambda: [0, 0])
    keys = []
    for r in rows:
        k = (r["topology"], r["tls"], r["acl"])
        if k not in keys:
            keys.append(k)
        g = groups[k + (r["strategy"],)]
        g[1] += 1
        g[0] += r["result"] == "MATCH"
    for k in keys:
        print("| " + " | ".join(k) + " | " + " | ".join(
            f"{groups[k + (s,)][0]}/{groups[k + (s,)][1]}" for s in strategies) + " |")

    failures = [r for r in rows if r["result"] != "MATCH"]
    if failures:
        print("\n## Runs that did not match\n")
        print("| Topology | TLS | ACL | Valkey | Strategy | Result | Cause |")
        print("|---|---|---|---|---|---|---|")
        logs = path.parent / "logs"
        for r in failures:
            name = f"{r['topology']}-tls-{r['tls']}-acl-{r['acl']}-valkey-{r['valkey']}-{r['strategy']}.log"
            print(f"| {r['topology']} | {r['tls']} | {r['acl']} | {r['valkey']} | {r['strategy']} | "
                  f"{r['result']} | `{cause(logs / name).replace('|', '/')}` |")


if __name__ == "__main__":
    main()
