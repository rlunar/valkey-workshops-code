"""Time the board's operations at a size you choose, on a key of its own.

    uv run python bench_board.py --players 100000

It fills game:{bench}:board, then times each operation the game runs (as the
game runs them, one round trip each) and deletes the key.
"""

import argparse
import asyncio
import random
import time

from glide import Batch
from rich.console import Console
from rich.table import Table

from harvest.board import connect

KEY = "game:{bench}:board"


def percentile(samples: list[float], fraction: float) -> float:
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]


async def main(players: int, changed: int, runs: int) -> None:
    client, rng = await connect(), random.Random(1)
    await client.custom_command(["DEL", KEY])
    for start in range(0, players, 10_000):  # fill in chunks of 10,000 members
        members = [p for n in range(start, min(players, start + 10_000)) for p in (str(rng.uniform(10, 5000)), f"bot:{n:06d}")]
        await client.custom_command(["ZADD", KEY, *members])

    async def tick() -> None:  # one ZADD with the players that grew this tick
        batch = Batch(is_atomic=False)
        members = [p for _ in range(changed) for p in (str(rng.uniform(10, 5000)), f"bot:{rng.randrange(players):06d}")]
        batch.custom_command(["ZADD", KEY, *members])
        await client.exec(batch, raise_on_error=True)

    me = f"bot:{players // 2:06d}"
    operations = {
        f"ZADD of {changed:,} players (a tick)": tick,
        "ZRANGE top 10 REV WITHSCORES": lambda: client.custom_command(["ZRANGE", KEY, "0", "9", "REV", "WITHSCORES"]),
        "ZREVRANK of one player": lambda: client.custom_command(["ZREVRANK", KEY, me]),
        "ZRANGE 5 around a rank REV": lambda: client.custom_command(
            ["ZRANGE", KEY, str(players // 2 - 2), str(players // 2 + 2), "REV", "WITHSCORES"]),
        "ZCARD": lambda: client.custom_command(["ZCARD", KEY]),
    }
    table = Table(title=f"{await client.custom_command(['ZCARD', KEY]):,} players, {runs:,} runs each")
    for column in ("operation", "p50 ms", "p99 ms"):
        table.add_column(column, justify="left" if column == "operation" else "right")
    for name, operation in operations.items():
        samples = []
        for _ in range(runs):
            started = time.perf_counter()
            await operation()
            samples.append((time.perf_counter() - started) * 1000)
        table.add_row(name, f"{percentile(samples, 0.5):.3f}", f"{percentile(samples, 0.99):.3f}")
    Console().print(table)
    await client.custom_command(["DEL", KEY])
    await client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--players", type=int, default=100_000)
    parser.add_argument("--changed", type=int, default=1_000)
    parser.add_argument("--runs", type=int, default=500)
    args = parser.parse_args()
    asyncio.run(main(args.players, args.changed, args.runs))
