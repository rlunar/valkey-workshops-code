"""Sustained write load against the source while a live migration runs.

Every 100 ms it sends rate/10 writes in pipelines, mixing:
  INCR   live:counter:<n % 1000>     hot keys rewritten many times
  HSET   live:hash:<n % 100>         growing hashes
  RPUSH  live:list                    one list that keeps growing
  XADD   live:stream                  one stream that keeps growing
  SET    live:str:<n> (+ PEXPIRE)     new keys, 10% with a 10-minute TTL

Usage: python writes.py <entry-host> <ops-per-second> <seconds>
"""

from __future__ import annotations

import sys
import time
from collections import defaultdict

from resp import open_topology


def main() -> None:
    entry, rate, seconds = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
    _, router = open_topology(entry)
    per_tick = max(1, rate // 10)
    seq = 0
    sent = 0
    started = time.monotonic()
    next_tick = started
    while time.monotonic() - started < seconds:
        pending = defaultdict(list)
        for _ in range(per_tick):
            kind = seq % 5
            if kind == 0:
                key = f"live:counter:{seq % 1000}"
                cmd = ["INCR", key]
            elif kind == 1:
                key = f"live:hash:{seq % 100}"
                cmd = ["HSET", key, f"f{seq}", str(seq)]
            elif kind == 2:
                key = "live:list"
                cmd = ["RPUSH", key, str(seq)]
            elif kind == 3:
                key = "live:stream"
                cmd = ["XADD", key, "*", "seq", str(seq)]
            else:
                key = f"live:str:{seq}"
                cmd = ["SET", key, str(seq)]
            conn = router(key)
            pending[conn].append(cmd)
            if kind == 4 and seq % 50 == 4:
                pending[conn].append(["PEXPIRE", key, 600_000])
            seq += 1
        for conn, commands in pending.items():
            for reply in conn.pipeline(commands):
                if isinstance(reply, Exception):
                    raise SystemExit(f"write failed: {reply}")
            sent += len(commands)
        next_tick += 0.1
        delay = next_tick - time.monotonic()
        if delay > 0:
            time.sleep(delay)
    elapsed = time.monotonic() - started
    print(f"sent {sent:,} writes in {elapsed:.1f}s ({sent / elapsed:,.0f}/s)")


if __name__ == "__main__":
    main()
