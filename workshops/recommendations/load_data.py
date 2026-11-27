"""Load the TMDB movies dataset into Valkey with GLIDE batches.

Reads the Parquet files in TMDB_DATASET_DIR (movies, Qwen3 embeddings, watch
history), keeps the --limit most-voted movies (default 250,000, about 6.7 GB in
Valkey with every watch), and writes:

  movie:<tmdb_id>               one HASH per movie
  user:{<user_id>}:watch:<seq>  one HASH per watch of a loaded movie
  movies:watch_count            SORTED SET of watches per movie

Run it before `movies.py index`: creating the index afterwards indexes the
existing keys in the background (backfill), which is faster for a bulk load
than updating the index on every write. Rerunning overwrites the same keys.
"""

from __future__ import annotations

import argparse
import calendar
import json
import time
from collections import Counter

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from glide_sync import Batch
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TimeElapsedColumn

from common import DIMENSIONS, WATCH_COUNTS, console, dataset_dir, text, watch_key
from valkey_client_manager import ValkeyClientManager

TAG_FIELDS = ["genres", "keywords", "cast", "director", "production_countries", "spoken_languages"]
SEPARATORS = {"keywords": "|"}  # every other list column uses ", "


def split(value: str | None, column: str) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(SEPARATORS.get(column, ", ")) if part.strip()]


def most_voted(limit: int) -> pa.Array:
    table = pq.read_table(dataset_dir() / "movies.parquet", columns=["id", "vote_count"])
    order = pc.sort_indices(table, sort_keys=[("vote_count", "descending"), ("id", "ascending")])
    return pc.take(table["id"], order[:limit])


def embeddings(ids: pa.Array) -> dict[int, bytes]:
    """FLOAT32 bytes per movie id; the files store float16, Valkey Search indexes FLOAT32."""
    vectors: dict[int, bytes] = {}
    for part in sorted(dataset_dir().glob("embeddings-*.parquet")):
        table = pq.read_table(part)
        table = table.filter(pc.is_in(table["id"], value_set=ids))
        flat = table["embedding"].combine_chunks().flatten().to_numpy(zero_copy_only=False)
        matrix = flat.reshape(-1, DIMENSIONS).astype(np.float32)
        for movie_id, row in zip(table["id"].to_pylist(), matrix):
            vectors[movie_id] = row.tobytes()
    return vectors


def movie_fields(movie: dict, vector: bytes | None) -> dict[str, str | bytes]:
    fields: dict[str, str | bytes] = {name: str(value) for name, value in movie.items() if value is not None and name != "id"}
    if movie["release_date"] is not None:
        fields["release_year"] = str(movie["release_date"].year)
    for name in TAG_FIELDS:
        values = split(movie[name], name)
        if values:
            # TAG fields split on ","; a comma inside one value would split it in two.
            fields[f"{name}_tags"] = ",".join(v.replace(",", " ") for v in values)
    if vector is not None:
        fields["embedding"] = vector
    return fields


def load_movies(client, ids: pa.Array, batch_size: int) -> dict[int, list[str]]:
    vectors = embeddings(ids)
    genres: dict[int, list[str]] = {}
    source = pq.ParquetFile(dataset_dir() / "movies.parquet")
    with progress() as bar:
        task = bar.add_task("movies", total=len(ids))
        for record_batch in source.iter_batches(batch_size=batch_size):
            record_batch = record_batch.filter(pc.is_in(record_batch["id"], value_set=ids))
            if not record_batch.num_rows:
                continue
            batch = Batch(is_atomic=False)
            for movie in record_batch.to_pylist():
                batch.hset(f"movie:{movie['id']}", movie_fields(movie, vectors.get(movie["id"])))
                genres[movie["id"]] = split(movie["genres"], "genres")
            client.exec(batch, raise_on_error=True)
            bar.advance(task, record_batch.num_rows)
    return genres


def load_watches(client, ids: pa.Array, genres: dict[int, list[str]], batch_size: int) -> Counter:
    counts: Counter = Counter()
    source = pq.ParquetFile(dataset_dir() / "watch_history.parquet")
    with progress() as bar:
        task = bar.add_task("watches", total=source.metadata.num_rows)
        for record_batch in source.iter_batches(batch_size=batch_size):
            bar.advance(task, record_batch.num_rows)
            record_batch = record_batch.filter(pc.is_in(record_batch["tmdb_id"], value_set=ids))
            if not record_batch.num_rows:
                continue
            batch = Batch(is_atomic=False)
            for w in record_batch.to_pylist():
                movie_genres = genres.get(w["tmdb_id"], [])
                fields = {
                    "user_id": str(w["user_id"]),
                    "tmdb_id": str(w["tmdb_id"]),
                    "rating": f"{w['rating']:.1f}",
                    # Naive UTC datetime from Parquet: timegm, not timestamp() (local time).
                    "watched_at": str(calendar.timegm(w["watched_at"].timetuple())),
                    "genres_tags": ",".join(movie_genres),
                    "primary_genre": movie_genres[0] if movie_genres else "",
                }
                if w["imdb_id"]:
                    fields["imdb_id"] = w["imdb_id"]
                batch.hset(watch_key(w["user_id"], w["watch_seq"]), fields)
                counts[str(w["tmdb_id"])] += 1
            client.exec(batch, raise_on_error=True)
    return counts


def load_counts(client, counts: Counter) -> None:
    """Watches per movie as a sorted set. An application would ZINCRBY on every watch."""
    client.custom_command(["DEL", WATCH_COUNTS])
    items = list(counts.items())
    for start in range(0, len(items), 10_000):
        batch = Batch(is_atomic=False)
        batch.zadd(WATCH_COUNTS, {member: float(score) for member, score in items[start:start + 10_000]})
        client.exec(batch, raise_on_error=True)


def progress() -> Progress:
    return Progress("[progress.description]{task.description}", BarColumn(), MofNCompleteColumn(),
                    TimeElapsedColumn(), console=console)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=250_000, help="number of most-voted movies to load")
    parser.add_argument("--batch", type=int, default=2_000, help="commands per GLIDE batch")
    parser.add_argument("--skip-watch", action="store_true", help="load movies only")
    args = parser.parse_args()

    if not (dataset_dir() / "movies.parquet").exists():
        raise SystemExit(f"No dataset in {dataset_dir()}; set TMDB_DATASET_DIR (see README.md)")
    # The published dataset carries embeddings for the most-voted movies only.
    subset = (json.loads((dataset_dir() / "embedding.json").read_text()).get("subset") or {})
    if subset.get("top_movies") and args.limit > subset["top_movies"]:
        console.print(f"[yellow]The dataset has embeddings for the {subset['top_movies']:,} most-voted movies; "
                      f"the other {args.limit - subset['top_movies']:,} load without a vector.[/yellow]")
    with ValkeyClientManager(default_port=16379, request_timeout_ms=60_000) as manager:
        client = manager.client
        started = time.monotonic()
        ids = most_voted(args.limit)
        genres = load_movies(client, ids, args.batch)
        console.print(f"Loaded {len(genres):,} movies in {time.monotonic() - started:.0f} s")
        if args.skip_watch:
            return
        started = time.monotonic()
        counts = load_watches(client, ids, genres, args.batch * 10)
        load_counts(client, counts)
        console.print(f"Loaded {sum(counts.values()):,} watches of {len(counts):,} movies "
                      f"in {time.monotonic() - started:.0f} s")
        memory = text(client.custom_command(["INFO", "memory"]))
        used = next(line.split(":")[1] for line in memory.splitlines() if line.startswith("used_memory_human:"))
        console.print(f"Valkey used_memory: {used}")


if __name__ == "__main__":
    main()
