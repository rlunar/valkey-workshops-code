"""Eviction under memory pressure: which keys does LRU keep, and which does LFU keep?

The demo gives the cache a small memory limit and a policy, then plays one access
pattern against it:

  1. write HOT keys and read each of them many times (popular airports)
  2. write COLD keys once each, more than fit in memory (a one-off batch job)

When memory is full, Valkey evicts keys to make room. allkeys-lru evicts the keys
used least recently, so the batch job pushes out the popular keys it never read.
allkeys-lfu evicts the keys used least often, so the popular keys survive.

The demo restores maxmemory and maxmemory-policy and deletes its keys when it ends.

Usage:
    uv run python samples/demo_eviction.py --policy allkeys-lru
    uv run python samples/demo_eviction.py --policy allkeys-lfu
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from glide_sync import Batch
from rich.console import Console
from rich.table import Table

from valkey_client_manager import ValkeyClientManager, decode_text, scan_keys

console = Console()
PREFIX = os.getenv("CACHE_KEY_PREFIX", "baseline:attendee:") + "evict:"


def config_get(client, name: str) -> str:
    reply = client.custom_command(["CONFIG", "GET", name])
    values = list(reply.values()) if isinstance(reply, dict) else reply[1::2]
    return decode_text(values[0])


def stat(client, name: str) -> int:
    info = decode_text(client.custom_command(["INFO", "stats"]))
    return next(int(line.split(":")[1]) for line in info.splitlines() if line.startswith(f"{name}:"))


def write(client, keys: list[str], value: str) -> None:
    """SET each key, 500 per round trip (a non-atomic batch is a pipeline)."""
    for start in range(0, len(keys), 500):
        batch = Batch(is_atomic=False)
        for key in keys[start:start + 500]:
            batch.set(key, value)
        client.exec(batch, raise_on_error=False)


def read(client, keys: list[str], times: int) -> None:
    """GET every key `times` times: each read updates the key's LRU clock and LFU counter."""
    for _ in range(times):
        batch = Batch(is_atomic=False)
        for key in keys:
            batch.get(key)
        client.exec(batch, raise_on_error=False)


def survivors(client, keys: list[str]) -> int:
    return int(client.custom_command(["EXISTS", *keys]))


def run(policy: str, maxmemory_mb: int, hot: int, cold: int, value_bytes: int, reads: int) -> None:
    with ValkeyClientManager(env_prefix="CACHE", fallback_prefix="VALKEY") as manager:
        client = manager.client
        original = {name: config_get(client, name) for name in ("maxmemory", "maxmemory-policy")}
        hot_keys = [f"{PREFIX}hot:{i}" for i in range(hot)]
        cold_keys = [f"{PREFIX}cold:{i}" for i in range(cold)]
        value = "x" * value_bytes
        try:
            client.custom_command(["CONFIG", "SET", "maxmemory-policy", policy])
            client.custom_command(["CONFIG", "SET", "maxmemory", f"{maxmemory_mb}mb"])
            console.print(f"[bold]{policy}[/bold], maxmemory {maxmemory_mb} MB: {hot} hot keys read {reads} times each, "
                          f"then {cold:,} cold keys written once ({value_bytes:,} bytes each)")
            evicted_before = stat(client, "evicted_keys")
            write(client, hot_keys, value)
            read(client, hot_keys, reads)
            write(client, cold_keys, value)
            evicted = stat(client, "evicted_keys") - evicted_before
            table = Table(title=f"After the batch job ({policy})", title_justify="left")
            for column in ("keys", "written", "still cached"):
                table.add_column(column, justify="right" if column != "keys" else "left")
            kept_hot, kept_cold = survivors(client, hot_keys), survivors(client, cold_keys)
            table.add_row("hot (read often)", str(hot), f"{kept_hot} ({kept_hot * 100 // hot}%)")
            table.add_row("cold (written once)", f"{cold:,}", f"{kept_cold:,} ({kept_cold * 100 // cold}%)")
            console.print(table)
            console.print(f"evicted_keys grew by {evicted:,}")
        finally:
            client.custom_command(["CONFIG", "SET", "maxmemory", original["maxmemory"]])
            client.custom_command(["CONFIG", "SET", "maxmemory-policy", original["maxmemory-policy"]])
            leftovers = list(scan_keys(client, f"{PREFIX}*", count=1000))
            for start in range(0, len(leftovers), 1000):
                client.custom_command(["UNLINK", *leftovers[start:start + 1000]])
            console.print(f"Restored maxmemory {original['maxmemory']} and maxmemory-policy {original['maxmemory-policy']}; "
                          f"deleted the demo keys")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--policy", choices=["allkeys-lru", "allkeys-lfu"], default="allkeys-lru")
    parser.add_argument("--maxmemory-mb", type=int, default=8, help="memory limit during the demo (default 8)")
    parser.add_argument("--hot", type=int, default=200, help="keys read often (default 200)")
    parser.add_argument("--cold", type=int, default=20_000, help="keys written once (default 20,000)")
    parser.add_argument("--value-bytes", type=int, default=1024, help="size of each value (default 1,024)")
    parser.add_argument("--reads", type=int, default=20, help="reads of each hot key (default 20)")
    args = parser.parse_args()
    run(args.policy, args.maxmemory_mb, args.hot, args.cold, args.value_bytes, args.reads)


if __name__ == "__main__":
    main()
