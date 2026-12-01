"""Project the memory a server needs, from what this module's keys use now.

  uv run python size.py [--plan product=1000000 session=500000 movie=250000] [--reserve 25]

For each key family (perf:product:, perf:session:, perf:movie:) it counts the keys, averages
MEMORY USAGE over a sample of up to 500 of them, and multiplies by the planned count. The
movies' index and vectors live in Valkey Search, outside MEMORY USAGE: load_catalog.py records
how much Valkey Search memory the catalog added (.runtime/catalog.json), scaled here with the
movies. The server's own baseline (used_memory_startup) is added once, and --reserve percent
is kept free for replication buffers, copy-on-write while saving, and fragmentation.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
from pathlib import Path

from rich.table import Table

from common import PREFIX, connect, console, info_fields, text

FAMILIES = ("product", "session", "movie")
CATALOG = Path(".runtime/catalog.json")


def parse_plan(items: list[str]) -> dict[str, int]:
    plan = {}
    for item in items:
        name, _, count = item.partition("=")
        if name not in FAMILIES or not count.isdigit():
            raise SystemExit(f"--plan takes family=count with family one of {', '.join(FAMILIES)}: {item!r}")
        plan[name] = int(count)
    return plan


def projected_bytes(avg_bytes: float, planned_keys: int) -> float:
    return avg_bytes * planned_keys


def with_reserve(total_bytes: float, reserve_percent: float) -> float:
    """The server memory to provision so that total_bytes uses (100 - reserve) percent of it."""
    return total_bytes / (1 - reserve_percent / 100)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


async def family_keys(client, family: str) -> list[str]:
    keys, cursor = [], "0"
    while True:
        cursor, batch = await client.custom_command(["SCAN", cursor, "MATCH", f"{PREFIX}{family}:*", "COUNT", "1000"])
        keys += [text(k) for k in batch]
        cursor = text(cursor)
        if cursor == "0":
            return keys


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", nargs="*", default=["product=1000000", "session=500000", "movie=250000"],
                        help="planned key counts, family=count")
    parser.add_argument("--reserve", type=float, default=25, help="percent of the server's memory kept free")
    args = parser.parse_args()
    plan = parse_plan(args.plan)

    client = await connect("perf-size")
    memory = info_fields(await client.custom_command(["INFO", "memory"]))
    catalog = json.loads(CATALOG.read_text()) if CATALOG.exists() else {"movies": 0, "index_bytes": 0}
    table = Table(title="Memory per key family, now and planned")
    for column in ("family", "keys now", "bytes/key", "keys planned", "planned"):
        table.add_column(column, justify="right")
    total = 0.0
    for family in FAMILIES:
        keys = await family_keys(client, family)
        sample = random.Random(18).sample(keys, min(500, len(keys)))
        sizes = [await client.custom_command(["MEMORY", "USAGE", key]) for key in sample]
        avg = sum(s for s in sizes if s) / len(sizes) if sizes else 0.0
        planned = plan.get(family, len(keys))
        total += projected_bytes(avg, planned)
        table.add_row(f"{PREFIX}{family}:", f"{len(keys):,}", f"{avg:,.0f}", f"{planned:,}", human(projected_bytes(avg, planned)))
    await client.close()

    index_now = catalog["index_bytes"]
    index_planned = index_now * plan.get("movie", catalog["movies"]) / catalog["movies"] if catalog["movies"] else 0.0
    baseline = int(memory.get("used_memory_startup", "0"))
    total += index_planned + baseline
    console.print(table)
    console.print(f"Valkey Search (index and vectors): {human(index_now)} now, {human(index_planned)} planned (scaled with the movies)")
    console.print(f"server baseline (used_memory_startup): {human(baseline)}")
    console.print(f"data and indexes planned: {human(total)}")
    console.print(f"provision at least {human(with_reserve(total, args.reserve))} of memory per node "
                  f"({args.reserve:g}% kept free)")


if __name__ == "__main__":
    asyncio.run(main())
