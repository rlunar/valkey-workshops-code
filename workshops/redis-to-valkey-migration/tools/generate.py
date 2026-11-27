"""Load test data into the Redis OSS source.

Profiles:
  mixed    --keys N        N keys spread over string, hash, list, set, sorted set
                           and stream (10 elements each), 30% with a TTL, plus one
                           stream with a consumer group and a pending entry.
  big      --elements N    one hash, list, set, sorted set and stream with N
                           elements each (default 1,000,000), built in chunks.
  strings  --keys N --size B   N string values of B bytes.

Usage: python generate.py <entry-host> <profile> [options]
"""

from __future__ import annotations

import argparse
import random
import time
from collections import defaultdict

from resp import open_topology

TYPES = ("string", "hash", "list", "set", "zset", "stream")
BATCH = 1000


def flush(pending, router_conns):
    for conn, commands in pending.items():
        for reply in conn.pipeline(commands):
            if isinstance(reply, Exception):
                raise SystemExit(f"write failed on {conn.host}: {reply}")
    pending.clear()


def mixed(router, keys: int, seed: int) -> int:
    rng = random.Random(seed)
    pending = defaultdict(list)
    queued = 0
    for i in range(keys):
        kind = TYPES[i % len(TYPES)]
        key = f"mixed:{kind}:{i}"
        if kind == "string":
            cmd = ["SET", key, f"value-{i}-" + "x" * rng.randint(8, 64)]
        elif kind == "hash":
            cmd = ["HSET", key] + [x for f in range(10) for x in (f"f{f}", f"{i}-{f}")]
        elif kind == "list":
            cmd = ["RPUSH", key] + [f"item-{i}-{e}" for e in range(10)]
        elif kind == "set":
            cmd = ["SADD", key] + [f"member-{i}-{e}" for e in range(10)]
        elif kind == "zset":
            cmd = ["ZADD", key] + [x for e in range(10) for x in (rng.randint(0, 10_000), f"m-{i}-{e}")]
        else:
            cmd = None
        conn = router(key)
        if cmd:
            pending[conn].append(cmd)
        else:
            for e in range(10):
                pending[conn].append(["XADD", key, "*", "n", str(e), "order", str(i)])
        if i % 10 < 3:
            pending[conn].append(["PEXPIRE", key, rng.randint(3_600_000, 7_200_000)])
        queued += 1
        if queued % BATCH == 0:
            flush(pending, None)
    # A consumer group with one delivered, unacknowledged entry: migration tools
    # that copy entries but not groups lose this state.
    group_key = "mixed:stream:with-group"
    conn = router(group_key)
    pending[conn].extend([
        ["XADD", group_key, "*", "event", "created"],
        ["XADD", group_key, "*", "event", "paid"],
        ["XGROUP", "CREATE", group_key, "billing", "0"],
        ["XREADGROUP", "GROUP", "billing", "worker-1", "COUNT", "1", "STREAMS", group_key, ">"],
    ])
    flush(pending, None)
    return keys + 1


def big(router, elements: int) -> int:
    chunk = 1000
    plan = {
        "big:hash": lambda s, e: ["HSET", "big:hash"] + [x for n in range(s, e) for x in (f"field:{n}", f"value:{n}")],
        "big:list": lambda s, e: ["RPUSH", "big:list"] + [f"item:{n}" for n in range(s, e)],
        "big:set": lambda s, e: ["SADD", "big:set"] + [f"member:{n}" for n in range(s, e)],
        "big:zset": lambda s, e: ["ZADD", "big:zset"] + [x for n in range(s, e) for x in (n, f"member:{n}")],
    }
    for key, build in plan.items():
        conn = router(key)
        started = time.monotonic()
        commands = [build(s, min(s + chunk, elements)) for s in range(0, elements, chunk)]
        for i in range(0, len(commands), 50):
            for reply in conn.pipeline(commands[i:i + 50]):
                if isinstance(reply, Exception):
                    raise SystemExit(f"{key}: {reply}")
        print(f"{key}: {elements:,} elements in {time.monotonic() - started:.1f}s")
    conn = router("big:stream")
    started = time.monotonic()
    for s in range(0, elements, chunk):
        batch = [["XADD", "big:stream", f"{n + 1}-0", "seq", str(n)] for n in range(s, min(s + chunk, elements))]
        for reply in conn.pipeline(batch):
            if isinstance(reply, Exception):
                raise SystemExit(f"big:stream: {reply}")
    print(f"big:stream: {elements:,} entries in {time.monotonic() - started:.1f}s")
    return 5


def strings(router, keys: int, size: int) -> int:
    value = "v" * size
    pending = defaultdict(list)
    for i in range(keys):
        key = f"str:{i}"
        pending[router(key)].append(["SET", key, value])
        if (i + 1) % BATCH == 0:
            flush(pending, None)
    flush(pending, None)
    return keys


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("entry")
    parser.add_argument("profile", choices=("mixed", "big", "strings"))
    parser.add_argument("--keys", type=int, default=20_000)
    parser.add_argument("--elements", type=int, default=1_000_000)
    parser.add_argument("--size", type=int, default=100)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    _, router = open_topology(args.entry)
    started = time.monotonic()
    if args.profile == "mixed":
        count = mixed(router, args.keys, args.seed)
    elif args.profile == "big":
        count = big(router, args.elements)
    else:
        count = strings(router, args.keys, args.size)
    print(f"loaded {count:,} keys ({args.profile}) in {time.monotonic() - started:.1f}s")


if __name__ == "__main__":
    main()
