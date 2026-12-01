"""Replay "more like this" vector searches on idx:perf:movies at several concurrencies, and report percentiles.

  uv run python replay_knn.py [--concurrency 1 8 32] [--seconds 10] [--ef 10]

The query vectors are the embeddings of 200 random movies of the catalog, read once at the
start: a "similar movies" panel asks for the 10 nearest neighbours of the movie on screen.
Each concurrency level runs for --seconds; that many tasks send one query at a time each,
over one GLIDE client. valkey-benchmark cannot send these queries: the vector is 4 KB of
binary data, which its command line and --dataset files do not carry.
"""

from __future__ import annotations

import argparse
import asyncio
import random
import time

from rich.table import Table

from common import MOVIES, MOVIES_INDEX, connect, console, latency_row, text


def knn_query(k: int, ef: int) -> str:
    return f"*=>[KNN {k} @embedding $vec EF_RUNTIME {ef}]"


async def sample_vectors(client, n: int, seed: int = 18) -> list[bytes]:
    keys, cursor = [], "0"
    while True:
        cursor, batch = await client.custom_command(["SCAN", cursor, "MATCH", f"{MOVIES}*", "COUNT", "1000"])
        keys += [text(k) for k in batch]
        cursor = text(cursor)
        if cursor == "0":
            break
    if not keys:
        raise SystemExit(f"no {MOVIES}* keys: run load_catalog.py first")
    vectors = []
    for key in random.Random(seed).sample(sorted(keys), min(n, len(keys))):
        vector = await client.hget(key, "embedding")
        if vector:
            vectors.append(vector)
    return vectors


async def run_level(client, vectors: list[bytes], concurrency: int, seconds: float, k: int, ef: int) -> list[float]:
    latencies: list[float] = []
    deadline = time.monotonic() + seconds
    query = knn_query(k, ef)

    async def worker(seed: int) -> None:
        rng = random.Random(seed)
        while time.monotonic() < deadline:
            args = ["FT.SEARCH", MOVIES_INDEX, query, "PARAMS", "2", "vec", rng.choice(vectors),
                    "RETURN", "1", "title", "DIALECT", "2"]
            start = time.perf_counter()
            await client.custom_command(args)
            latencies.append((time.perf_counter() - start) * 1000)

    await asyncio.gather(*(worker(i) for i in range(concurrency)))
    return latencies


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 8, 32], help="concurrent queries, one run each")
    parser.add_argument("--seconds", type=float, default=10, help="duration of each run")
    parser.add_argument("--k", type=int, default=10, help="neighbours per query")
    parser.add_argument("--ef", type=int, default=10, help="EF_RUNTIME: candidates HNSW explores (higher: better recall, slower)")
    args = parser.parse_args()

    client = await connect("perf-knn", timeout_ms=10_000)
    vectors = await sample_vectors(client, 200)
    table = Table(title=f"KNN {args.k}, EF_RUNTIME {args.ef}, {args.seconds:g} s per run ({len(vectors)} query vectors)")
    for column in ("concurrency", "queries/s", "p50 ms", "p95 ms", "p99 ms", "max ms"):
        table.add_column(column, justify="right")
    for concurrency in args.concurrency:
        latencies = await run_level(client, vectors, concurrency, args.seconds, args.k, args.ef)
        row = latency_row(latencies)
        table.add_row(str(concurrency), f"{len(latencies) / args.seconds:,.0f}",
                      *(f"{row[p]:.2f}" for p in ("p50", "p95", "p99", "max")))
    await client.close()
    console.print(table)


if __name__ == "__main__":
    asyncio.run(main())
