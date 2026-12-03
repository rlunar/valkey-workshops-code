"""What each way costs: the memory it holds, and the work a new watch takes.

  uv run python cost.py

Memory, from MEMORY USAGE (every key of the small families, a sample of 500 of the large ones,
scaled to the number of keys) and from the memory Valkey Search added for each index while
load_streaming.py created it (.runtime/indexes.json).

Writes: 3,000 new watches by a user who does not exist (99999), written three ways, one batch of
commands per watch, after a warm-up of 500 watches each:

  hash, no index            HSET dm:scratch:<n>               a key no index reads
  hash, indexed by Search   HSET dm:watch:99999:<n>           idx:dm:watch indexes it as part of the write
  hash and structures       HSET + SADD dm:seen + ZINCRBY dm:views   what the plain questions need

Every change is undone afterwards (keys deleted, counters put back), so the other lessons see the
same data. The last line checks, 1,000 times, whether Search can already find a watch the instant
its HSET returns.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from pathlib import Path

from glide import Batch
from rich.table import Table

from common import GENRE, MOVIE, MOVIES_INDEX, RATINGS, SEEN, VIEWS, WATCH, WATCH_INDEX, YEARS, connect, console, text

GHOST = 99999
SCRATCH = "dm:scratch:"
MOVIE_IDS = [603, 9598, 1726, 129, 70160]
INDEXES = Path(".runtime/indexes.json")


async def keys_of(client, pattern: str) -> list[str]:
    keys, cursor = [], "0"
    while True:
        cursor, batch = await client.custom_command(["SCAN", cursor, "MATCH", pattern, "COUNT", "1000"])
        keys += [text(k) for k in batch]
        cursor = text(cursor)
        if cursor == "0":
            return keys


async def usage(client, keys: list[str]) -> int:
    sizes = [await client.custom_command(["MEMORY", "USAGE", k]) for k in keys]
    return int(sum(s or 0 for s in sizes))


async def family(client, pattern: str) -> tuple[int, int]:
    """(number of keys, estimated bytes) of the keys matching a pattern."""
    keys = await keys_of(client, pattern)
    sample = keys if len(keys) <= 500 else random.Random(19).sample(keys, 500)
    return len(keys), int(await usage(client, sample) / max(len(sample), 1) * len(keys))


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


async def memory(client) -> None:
    table = Table(title="Memory, by who reads the data")
    for column, align in (("way", "left"), ("what", "left"), ("keys", "right"), ("memory", "right")):
        table.add_column(column, justify=align)
    movies = await family(client, f"{MOVIE}*")
    watches = await family(client, f"{WATCH}*")
    genres = await family(client, f"{GENRE}*")
    seen = await family(client, f"{SEEN}*")
    sorted_sets = await usage(client, [VIEWS, YEARS, RATINGS])
    table.add_row("the data", "dm:movie: hashes (their vectors are in the index)", f"{movies[0]:,}", human(movies[1]))
    table.add_row("the data", "dm:watch: hashes", f"{watches[0]:,}", human(watches[1]))
    table.add_row("plain structures", "dm:genre: sets", f"{genres[0]:,}", human(genres[1]))
    table.add_row("plain structures", "dm:seen: sets", f"{seen[0]:,}", human(seen[1]))
    table.add_row("plain structures", "dm:views, dm:years, dm:ratings", "3", human(sorted_sets))
    grown = json.loads(INDEXES.read_text()) if INDEXES.exists() else {}
    for index, label in ((WATCH_INDEX, "numbers and a tag per watch"), (MOVIES_INDEX, "text, tags, numbers and 1,024-dim vectors")):
        table.add_row("Valkey Search", f"{index}: {label}", "", human(grown.get(index, 0)))
    console.print(table)
    plain = genres[1] + seen[1] + sorted_sets
    console.print(f"plain structures: {human(plain)} in all; the Search index of the watches alone (no vectors): {human(grown.get(WATCH_INDEX, 0))}")


async def write(client, count: int, way: str, offset: int = 0) -> float:
    started = time.perf_counter()
    for n in range(offset, offset + count):
        movie = MOVIE_IDS[n % len(MOVIE_IDS)]
        batch = Batch(is_atomic=False)
        fields = {"user_id": str(GHOST), "tmdb_id": str(movie), "rating": "4.0", "watched_at": "1796000000", "primary_genre": "Drama"}
        batch.hset(f"{SCRATCH if way == 'scratch' else WATCH}{GHOST}:{n}", fields)
        if way == "structures":
            batch.sadd(f"{SEEN}{GHOST}", [str(movie)])
            batch.zincrby(VIEWS, 1, str(movie))
        await client.exec(batch, raise_on_error=True)
    return count / (time.perf_counter() - started)


async def undo(client, count: int, offset: int, structures: bool) -> None:
    await client.unlink([f"{p}{GHOST}:{n}" for p in (SCRATCH, WATCH) for n in range(offset, offset + count)])
    if structures:
        await client.unlink([f"{SEEN}{GHOST}"])
        for movie in MOVIE_IDS:
            await client.zincrby(VIEWS, -sum(1 for n in range(offset, offset + count) if MOVIE_IDS[n % len(MOVIE_IDS)] == movie), str(movie))


async def visible_at_once(client, tries: int) -> int:
    """How many times a watch was already found by Search when its HSET returned."""
    found = 0
    for n in range(tries):
        key = f"{WATCH}{GHOST}:v{n}"
        await client.hset(key, {"user_id": str(GHOST), "tmdb_id": "603", "rating": "4.0", "watched_at": "1796000000", "primary_genre": "Drama"})
        reply = await client.custom_command(["FT.SEARCH", WATCH_INDEX, f"@user_id:[{GHOST} {GHOST}] @tmdb_id:[603 603]", "LIMIT", "0", "0"])
        found += reply[0] >= 1
        await client.unlink([key])
    return found


async def main() -> None:
    client = await connect("dm-cost", timeout_ms=60_000)
    await memory(client)
    count, warmup = 3000, 500
    table = Table(title=f"Writing {count:,} watches, one batch each")
    for column, align in (("way", "left"), ("commands per watch", "right"), ("watches/s", "right")):
        table.add_column(column, justify=align)
    for label, way, commands in (("hash, no index", "scratch", "1"), ("hash, indexed by Search", "indexed", "1"),
                                 ("hash and plain structures", "structures", "3")):
        await write(client, warmup, way)
        await undo(client, warmup, 0, way == "structures")
        rate = await write(client, count, way, offset=warmup)
        await undo(client, count, warmup, way == "structures")
        table.add_row(label, commands, f"{rate:,.0f}")
    console.print(table)
    tries = 1000
    console.print(f"Search found the new watch the instant its HSET returned: {await visible_at_once(client, tries)} of {tries:,} times")
    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
