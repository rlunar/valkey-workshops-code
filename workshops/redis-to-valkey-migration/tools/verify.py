"""Compare every key of the source with the target.

For each source key: the target must have the same type, a TTL within
--ttl-tolerance milliseconds (or no TTL on both), and the same content digest.
Collections are read in chunks, so keys with millions of elements are compared
completely. Streams also compare their consumer groups (name, last-delivered
id, pending count), which some migration methods do not copy.

Exit status 0 when every key matches and the key counts are equal.

Usage: python verify.py <source-entry> <target-entry> [--ttl-tolerance MS] [--json]
       python verify.py --pairs redis-1=valkey-1,redis-2=valkey-4 ...

--pairs compares each source node with one target node directly (the target
may be a cluster replica; it is read with READONLY). Use it before a cluster
cutover, while Valkey nodes are still replicas inside the Redis cluster.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter

from resp import Connection, ReplyError, open_topology

CHUNK = 10_000
SMALL = 1_000  # read collections up to this size with one command


def _sha(parts) -> str:
    digest = hashlib.sha256()
    for part in parts:
        if isinstance(part, int):
            part = str(part).encode()
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    return digest.hexdigest()


def _scan_pairs(conn: Connection, command: str, key: bytes):
    cursor = b"0"
    while True:
        cursor, items = conn.call(command, key, cursor, "COUNT", CHUNK)
        yield from items
        if cursor == b"0":
            return


def digest(conn: Connection, key: bytes, kind: str) -> str:
    if kind == "string":
        return _sha([conn.call("GET", key) or b""])
    if kind == "hash":
        items = list(_scan_pairs(conn, "HSCAN", key))
        pairs = sorted(zip(items[0::2], items[1::2]))
        return _sha([x for pair in pairs for x in pair])
    if kind == "set":
        return _sha(sorted(_scan_pairs(conn, "SSCAN", key)))
    if kind == "list":
        size = conn.call("LLEN", key)
        parts = []
        for start in range(0, size, CHUNK):
            parts.extend(conn.call("LRANGE", key, start, start + CHUNK - 1))
        return _sha(parts)
    if kind == "zset":
        size = conn.call("ZCARD", key)
        parts = []
        for start in range(0, size, CHUNK):
            parts.extend(conn.call("ZRANGE", key, start, start + CHUNK - 1, "WITHSCORES"))
        return _sha(parts)
    if kind == "stream":
        parts, start = [], b"-"
        while True:
            entries = conn.call("XRANGE", key, start, "+", "COUNT", CHUNK)
            for entry_id, fields in entries:
                parts.append(entry_id)
                parts.extend(fields)
            if len(entries) < CHUNK:
                break
            start = b"(" + entries[-1][0]
        groups = []
        for group in conn.call("XINFO", "GROUPS", key):
            info = dict(zip(group[0::2], group[1::2]))
            groups.append(b"%s|%s|%d" % (info[b"name"], info[b"last-delivered-id"], info[b"pending"]))
        return _sha(parts + [b"groups"] + sorted(groups))
    return f"unsupported-type:{kind}"


def scan_keys(conn: Connection):
    cursor = b"0"
    while True:
        cursor, keys = conn.call("SCAN", cursor, "COUNT", CHUNK)
        yield from keys
        if cursor == b"0":
            return


def dbsize(primaries) -> int:
    return sum(conn.call("DBSIZE") for conn in primaries)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", nargs="?")
    parser.add_argument("target", nargs="?")
    parser.add_argument("--pairs", help="comma-separated source=target node pairs")
    parser.add_argument("--ttl-tolerance", type=int, default=5_000)
    parser.add_argument("--json", action="store_true", help="print one JSON summary line")
    parser.add_argument("--show", type=int, default=10, help="mismatched keys to list")
    args = parser.parse_args()

    started = time.monotonic()
    if args.pairs:
        # One source node per pair; each key is read from that pair's target.
        pairs = []
        for item in args.pairs.split(","):
            src_name, dst_name = item.split("=")
            src, dst = Connection(src_name), Connection(dst_name)
            dst.call("READONLY") if os.environ.get("TOPOLOGY") == "cluster" else None
            pairs.append((src, dst))
        owner = {}
        src_primaries = [src for src, _ in pairs]
        dst_primaries = [dst for _, dst in pairs]
        src_router = lambda key: owner[key][0]  # noqa: E731
        dst_router = lambda key: owner[key][1]  # noqa: E731
    else:
        if not (args.source and args.target):
            parser.error("give <source-entry> <target-entry> or --pairs")
        owner = None
        src_primaries, src_router = open_topology(args.source)
        dst_primaries, dst_router = open_topology(args.target)

    checked = 0
    by_type = Counter()
    problems: Counter = Counter()
    examples: list[str] = []

    def problem(kind: str, key: bytes, detail: str = "") -> None:
        problems[kind] += 1
        if len(examples) < args.show:
            examples.append(f"{kind}: {key.decode(errors='replace')} {detail}".rstrip())

    for index, src in enumerate(src_primaries):
        for key in scan_keys(src):
            checked += 1
            if owner is not None:
                owner[key] = pairs[index]
            src_conn, dst_conn = src_router(key), dst_router(key)
            kind = src_conn.call("TYPE", key).decode()
            by_type[kind] += 1
            try:
                dst_kind = dst_conn.call("TYPE", key).decode()
            except ReplyError as error:
                problem("error", key, str(error))
                continue
            if dst_kind == "none":
                if src_conn.call("EXISTS", key):
                    problem("missing", key, kind)
                continue
            if dst_kind != kind:
                problem("type", key, f"{kind} -> {dst_kind}")
                continue
            src_ttl, dst_ttl = src_conn.call("PTTL", key), dst_conn.call("PTTL", key)
            if (src_ttl < 0) != (dst_ttl < 0) or (src_ttl >= 0 and abs(src_ttl - dst_ttl) > args.ttl_tolerance):
                problem("ttl", key, f"{src_ttl} -> {dst_ttl}")
            if digest(src_conn, key, kind) != digest(dst_conn, key, kind):
                problem("value", key, kind)

    source_keys, target_keys = dbsize(src_primaries), dbsize(dst_primaries)
    if target_keys > source_keys:
        problems["extra"] = target_keys - source_keys
    elapsed = time.monotonic() - started
    ok = not problems and source_keys == target_keys
    summary = {
        "ok": ok,
        "checked": checked,
        "source_keys": source_keys,
        "target_keys": target_keys,
        "types": dict(by_type),
        "problems": dict(problems),
        "seconds": round(elapsed, 1),
    }
    if args.json:
        print(json.dumps(summary, sort_keys=True))
    else:
        print(f"checked {checked:,} keys in {elapsed:.1f}s: source {source_keys:,}, target {target_keys:,}")
        print("types: " + ", ".join(f"{k} {v:,}" for k, v in sorted(by_type.items())))
        if problems:
            print("problems: " + ", ".join(f"{k} {v:,}" for k, v in sorted(problems.items())))
            for line in examples:
                print(f"  {line}")
        print("RESULT: " + ("MATCH" if ok else "MISMATCH"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
