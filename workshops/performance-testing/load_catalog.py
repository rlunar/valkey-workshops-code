"""Load a small movie catalog with embeddings under perf:movie:, index it, and write search queries to replay.

  uv run python load_catalog.py [--limit 10000]

Reads the TMDB dataset the workshop instance downloads (the same files as the Valkey Search
module, TMDB_DATASET_DIR), keeps the --limit most-voted movies, and writes:

  perf:movie:<tmdb_id>   HASH: title, overview, genres_tags, release_year, vote_average,
                         vote_count, embedding (1024 x FLOAT32, Qwen3-Embedding-0.6B)
  idx:perf:movies        the index: TEXT, TAG, NUMERIC and an HNSW VECTOR field
  .runtime/queries.csv   500 searches (a title word and a genre) for valkey-benchmark --dataset
  .runtime/catalog.json  how many movies, and how much Valkey Search memory they added (for size.py)

It uses its own prefix and index, so it does not touch the Search module's movie: keys.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import random
import re
import time
from pathlib import Path

import numpy as np
import pyarrow.compute as pc
import pyarrow.parquet as pq
from glide import Batch

from common import DIMENSIONS, MOVIES, MOVIES_INDEX, connect, console, info_fields, text

COLUMNS = ["id", "title", "overview", "genres", "release_date", "vote_average", "vote_count"]
SCHEMA = [
    "title", "TEXT", "overview", "TEXT",
    "genres_tags", "TAG", "SEPARATOR", ",",
    "release_year", "NUMERIC", "vote_average", "NUMERIC", "vote_count", "NUMERIC",
    "embedding", "VECTOR", "HNSW", "10", "TYPE", "FLOAT32", "DIM", str(DIMENSIONS),
    "DISTANCE_METRIC", "COSINE", "M", "16", "EF_CONSTRUCTION", "200",
]
QUERIES = Path(".runtime/queries.csv")
CATALOG = Path(".runtime/catalog.json")
# The index's stop words of four letters or more (FT.INFO lists them): a query of only a stop word is a syntax error.
STOP_WORDS = {"into", "such", "that", "their", "then", "there", "these", "they", "this", "will", "with"}


def dataset_dir() -> Path:
    return Path(os.environ.get("TMDB_DATASET_DIR", "~/workshop/datasets/tmdb-movies/build/dataset")).expanduser()


def most_voted(limit: int):
    table = pq.read_table(dataset_dir() / "movies.parquet", columns=COLUMNS)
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


def fields(movie: dict, vector: bytes | None) -> dict:
    genres = [g.strip() for g in (movie["genres"] or "").split(",") if g.strip()]
    out = {"title": movie["title"] or "", "overview": movie["overview"] or "", "genres_tags": ",".join(genres),
           "vote_average": str(movie["vote_average"]), "vote_count": str(movie["vote_count"])}
    if movie["release_date"] is not None:
        out["release_year"] = str(movie["release_date"].year)
    if vector is not None:
        out["embedding"] = vector
    return out


def queries(movies: list[dict], n: int = 500, seed: int = 18) -> list[tuple[str, str]]:
    """(word, genre) pairs: the longest plain word of a random title that is not a stop word, and the movie's first genre."""
    rng, out = random.Random(seed), []
    candidates = [m for m in movies if m["genres"]]
    while len(out) < n and candidates:
        movie = rng.choice(candidates)
        words = [w for w in (w.lower() for w in re.findall(r"[A-Za-z]{4,}", movie["title"] or "")) if w not in STOP_WORDS]
        if words:
            out.append((max(words, key=len), movie["genres"].split(",")[0].strip()))
    return out


async def search_memory(client) -> int:
    """Valkey Search's memory (INFO search), which holds the indexes and the vectors."""
    return int(info_fields(await client.custom_command(["INFO", "search"])).get("search_used_memory_bytes", "0"))


async def wait_for_index(client) -> float:
    started = time.monotonic()
    while True:
        reply = await client.custom_command(["FT.INFO", MOVIES_INDEX])
        info = reply if isinstance(reply, dict) else dict(zip(reply[::2], reply[1::2]))
        info = {text(k): v for k, v in info.items()}
        if text(info.get("backfill_in_progress")) == "0" or text(info.get("state")) == "ready":
            return time.monotonic() - started
        await asyncio.sleep(0.5)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, default=10_000, help="number of most-voted movies to load")
    args = parser.parse_args()

    started = time.monotonic()
    table = most_voted(args.limit)
    movies = table.to_pylist()
    vectors = embeddings(table["id"])
    console.print(f"read {len(movies):,} movies and {len(vectors):,} embeddings in {time.monotonic() - started:.1f} s")

    client = await connect("perf-load", timeout_ms=60_000)
    before = await search_memory(client)
    started = time.monotonic()
    for i in range(0, len(movies), 500):
        batch = Batch(is_atomic=False)
        for movie in movies[i:i + 500]:
            batch.hset(f"{MOVIES}{movie['id']}", fields(movie, vectors.get(movie["id"])))
        await client.exec(batch, raise_on_error=True)
    console.print(f"wrote {len(movies):,} hashes under {MOVIES} in {time.monotonic() - started:.1f} s")

    existing = {text(name) for name in await client.custom_command(["FT._LIST"])}
    if MOVIES_INDEX not in existing:
        await client.custom_command(["FT.CREATE", MOVIES_INDEX, "ON", "HASH", "PREFIX", "1", MOVIES, "SCHEMA", *SCHEMA])
    console.print(f"{MOVIES_INDEX} ready after {await wait_for_index(client):.1f} s of backfill")
    index_bytes = await search_memory(client) - before
    await client.close()
    console.print(f"Valkey Search memory grew by {index_bytes / 2**20:,.1f} MB")

    QUERIES.parent.mkdir(exist_ok=True)
    with QUERIES.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["word", "genre"])
        writer.writerows(queries(movies))
    CATALOG.write_text(json.dumps({"movies": len(movies), "index_bytes": index_bytes}) + "\n")
    console.print(f"wrote {QUERIES} (500 searches) and {CATALOG}")


if __name__ == "__main__":
    asyncio.run(main())
