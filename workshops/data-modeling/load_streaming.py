"""Load a small streaming service under dm:, once, in the shapes both ways need.

  uv run python load_streaming.py [--movies 10000] [--users 20000]

Reads the TMDB dataset the workshop instance downloads (TMDB_DATASET_DIR, the same files as the
Valkey Search module): the --movies most-voted movies, and the watches that users 1..--users made
of them. It writes, for the same data:

  what Valkey Search reads            dm:movie:<id> and dm:watch:<user>:<seq> hashes
  what plain structures read          dm:genre:<name> and dm:seen:<user> sets, dm:views, dm:years and
                                      dm:ratings sorted sets
  the two indexes                     idx:dm:movies (text, tags, numbers, vectors), idx:dm:watch
                                      (.runtime/indexes.json records how much memory each index added)

The sets and sorted sets are the extra structures an application keeps next to the hashes so that
each question has a command that answers it directly.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pyarrow.compute as pc
import pyarrow.parquet as pq
from glide import Batch

from common import (DIMENSIONS, GENRE, MOVIE, MOVIES_INDEX, RATINGS, SEEN, VIEWS, WATCH, WATCH_INDEX, YEARS, connect, console,
                    dataset_dir, info_fields, pairs, text)

MOVIE_COLUMNS = ["id", "title", "overview", "genres", "release_date", "vote_average", "vote_count"]
MOVIE_SCHEMA = [
    "title", "TEXT", "overview", "TEXT", "tmdb_id", "NUMERIC",
    "genres_tags", "TAG", "SEPARATOR", ",",
    "release_year", "NUMERIC", "vote_average", "NUMERIC", "vote_count", "NUMERIC",
    "embedding", "VECTOR", "HNSW", "10", "TYPE", "FLOAT32", "DIM", str(DIMENSIONS),
    "DISTANCE_METRIC", "COSINE", "M", "16", "EF_CONSTRUCTION", "200",
]
RUNTIME = Path(".runtime")
WATCH_SCHEMA = ["user_id", "NUMERIC", "tmdb_id", "NUMERIC", "rating", "NUMERIC", "watched_at", "NUMERIC", "primary_genre", "TAG"]


def genres_of(value: str | None) -> list[str]:
    return [g.strip() for g in (value or "").split(",") if g.strip()]


def most_voted(limit: int):
    table = pq.read_table(dataset_dir() / "movies.parquet", columns=MOVIE_COLUMNS)
    order = pc.sort_indices(table, sort_keys=[("vote_count", "descending"), ("id", "ascending")])
    return pc.take(table, order[:limit])


def embeddings(ids) -> dict[int, bytes]:
    """FLOAT32 bytes per movie id; the files store float16, Valkey Search indexes FLOAT32."""
    vectors: dict[int, bytes] = {}
    for part in sorted(dataset_dir().glob("embeddings-*.parquet")):
        table = pq.read_table(part)
        table = table.filter(pc.is_in(table["id"], value_set=ids))
        flat = table["embedding"].combine_chunks().flatten().to_numpy(zero_copy_only=False)
        for movie_id, row in zip(table["id"].to_pylist(), flat.reshape(-1, DIMENSIONS).astype(np.float32)):
            vectors[movie_id] = row.tobytes()
    return vectors


def movie_hash(movie: dict, vector: bytes | None) -> dict:
    fields = {"title": movie["title"] or "", "overview": movie["overview"] or "", "tmdb_id": str(movie["id"]),
              "genres_tags": ",".join(genres_of(movie["genres"])), "vote_average": str(movie["vote_average"]),
              "vote_count": str(movie["vote_count"])}
    if movie["release_date"] is not None:
        fields["release_year"] = str(movie["release_date"].year)
    if vector is not None:
        fields["embedding"] = vector
    return fields


async def run(client, batch: Batch) -> None:
    await client.exec(batch, raise_on_error=True)


async def load_movies(client, movies: list[dict], vectors: dict[int, bytes]) -> None:
    by_genre: dict[str, list[str]] = defaultdict(list)
    years: dict[str, int] = {}
    ratings: dict[str, float] = {}
    for i in range(0, len(movies), 500):
        batch = Batch(is_atomic=False)
        for movie in movies[i:i + 500]:
            batch.hset(f"{MOVIE}{movie['id']}", movie_hash(movie, vectors.get(movie["id"])))
        await run(client, batch)
    for movie in movies:
        mid = str(movie["id"])
        for genre in genres_of(movie["genres"]):
            by_genre[genre].append(mid)
        if movie["release_date"] is not None:
            years[mid] = movie["release_date"].year
        ratings[mid] = float(movie["vote_average"])
    batch = Batch(is_atomic=False)
    for genre, ids in by_genre.items():
        batch.sadd(f"{GENRE}{genre}", ids)
    batch.zadd(YEARS, {k: float(v) for k, v in years.items()})
    batch.zadd(RATINGS, ratings)
    await run(client, batch)


async def load_watches(client, watches: list[dict], genre_of: dict[int, str]) -> Counter:
    views: Counter = Counter()
    seen: dict[int, list[str]] = defaultdict(list)
    for i in range(0, len(watches), 2000):
        batch = Batch(is_atomic=False)
        for w in watches[i:i + 2000]:
            batch.hset(f"{WATCH}{w['user_id']}:{w['watch_seq']}",
                       {"user_id": str(w["user_id"]), "tmdb_id": str(w["tmdb_id"]), "rating": str(w["rating"]),
                        "watched_at": str(int(w["watched_at"].timestamp())), "primary_genre": genre_of.get(w["tmdb_id"], "")})
            views[str(w["tmdb_id"])] += 1
            seen[w["user_id"]].append(str(w["tmdb_id"]))
        await run(client, batch)
    for i, (user, ids) in enumerate(seen.items()):
        if i % 1000 == 0:
            batch = Batch(is_atomic=False)
        batch.sadd(f"{SEEN}{user}", ids)
        if i % 1000 == 999 or i == len(seen) - 1:
            await run(client, batch)
    await client.zadd(VIEWS, {k: float(v) for k, v in views.items()})
    return views


async def search_memory(client) -> int:
    """Valkey Search's memory (INFO search): the indexes, their vectors and their graphs."""
    return int(info_fields(await client.custom_command(["INFO", "search"])).get("search_used_memory_bytes", "0"))


async def wait_for(client, index: str) -> None:
    while True:
        info = pairs(await client.custom_command(["FT.INFO", index]))
        if text(info.get("backfill_in_progress")) == "0" or text(info.get("state")) == "ready":
            return
        await asyncio.sleep(0.5)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--movies", type=int, default=10_000, help="number of most-voted movies")
    parser.add_argument("--users", type=int, default=20_000, help="users 1..N, and their watches of those movies")
    args = parser.parse_args()

    started = time.monotonic()
    table = most_voted(args.movies)
    movies = table.to_pylist()
    genre_of = {m["id"]: (genres_of(m["genres"]) or [""])[0] for m in movies}
    watches = pq.read_table(dataset_dir() / "watch_history.parquet", columns=["user_id", "watch_seq", "tmdb_id", "rating", "watched_at"])
    watches = watches.filter(pc.and_(pc.less_equal(watches["user_id"], args.users), pc.is_in(watches["tmdb_id"], value_set=table["id"])))
    console.print(f"read {len(movies):,} movies and {watches.num_rows:,} watches in {time.monotonic() - started:.1f} s")

    client = await connect("dm-load", timeout_ms=120_000)
    started = time.monotonic()
    await load_movies(client, movies, embeddings(table["id"]))
    console.print(f"wrote the movies, their genre sets, dm:years and dm:ratings in {time.monotonic() - started:.1f} s")
    started = time.monotonic()
    views = await load_watches(client, watches.to_pylist(), genre_of)
    console.print(f"wrote {watches.num_rows:,} watch hashes, {len({w for w in watches['user_id'].to_pylist()}):,} dm:seen sets and dm:views "
                  f"({len(views):,} movies) in {time.monotonic() - started:.1f} s")

    existing = {text(name) for name in await client.custom_command(["FT._LIST"])}
    grown = {}
    for index, prefix, schema in ((MOVIES_INDEX, MOVIE, MOVIE_SCHEMA), (WATCH_INDEX, WATCH, WATCH_SCHEMA)):
        started, before = time.monotonic(), await search_memory(client)
        if index not in existing:
            await client.custom_command(["FT.CREATE", index, "ON", "HASH", "PREFIX", "1", prefix, "SCHEMA", *schema])
        await wait_for(client, index)
        grown[index] = await search_memory(client) - before
        console.print(f"{index} ready after {time.monotonic() - started:.1f} s of backfill; Valkey Search memory grew by {grown[index] / 2**20:,.1f} MB")
    RUNTIME.mkdir(exist_ok=True)
    (RUNTIME / "indexes.json").write_text(json.dumps(grown) + "\n")
    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
