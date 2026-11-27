"""Load the dataset into Valkey with Search (valkey/valkey-bundle).

Keys:
  movie:<tmdb_id>               HASH, every non-null source column as text, plus
                                release_year, *_tags fields (lists joined by ","),
                                and embedding (1024 x FLOAT32, little-endian bytes)
  user:{<user_id>}:watch:<seq>  HASH, one watch; the hash tag keeps a user's
                                history in one slot for single-slot indexes
Indexes:
  idx:movies   TEXT title/overview, TAG genres/keywords/cast/director/language/ids,
               NUMERIC scores and dates, VECTOR HNSW 1024 COSINE
  idx:watch    every watch: user, movie ids, rating, time, the movie's genres

Connection settings come from the environment: VALKEY_HOST (127.0.0.1),
VALKEY_PORT (6379), VALKEY_USERNAME, VALKEY_PASSWORD, VALKEY_TLS=true with
VALKEY_CA_CERT. The password is never printed.

Usage: uv run --locked --group valkey python loaders/valkey_load.py [--limit N] [--skip-watch]
"""

from __future__ import annotations

import argparse
import calendar
import os
import sys
import time
from pathlib import Path

import numpy as np
import valkey

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import LIST_SEPARATORS, dimensions, embeddings, movie_batches, selected_ids, split, watch_batches  # noqa: E402

TAG_FIELDS = ["genres", "keywords", "cast", "director", "production_countries", "spoken_languages"]
NUMERIC = ["vote_average", "vote_count", "popularity", "runtime", "revenue", "budget",
           "imdb_rating", "imdb_votes", "release_year"]


def client() -> valkey.Valkey:
    tls = os.environ.get("VALKEY_TLS", "false").lower() == "true"
    return valkey.Valkey(
        host=os.environ.get("VALKEY_HOST", "127.0.0.1"),
        port=int(os.environ.get("VALKEY_PORT", "6379")),
        username=os.environ.get("VALKEY_USERNAME") or None,
        password=os.environ.get("VALKEY_PASSWORD") or None,
        ssl=tls,
        ssl_ca_certs=os.environ.get("VALKEY_CA_CERT") if tls else None,
        socket_timeout=300,
    )


def movie_fields(movie: dict, vectors: np.ndarray, row: dict[int, int]) -> dict:
    fields = {}
    for name, value in movie.items():
        if value is None or name == "id":
            continue
        fields[name] = str(value)
    if movie["release_date"] is not None:
        fields["release_year"] = str(movie["release_date"].year)
    for name in TAG_FIELDS:
        values = split(movie[name], name)
        if values:
            # TAG fields split on ","; commas inside a value would split it.
            fields[f"{name}_tags"] = ",".join(v.replace(",", " ") for v in values)
    n = row.get(movie["id"])
    if n is not None:
        fields["embedding"] = vectors[n].tobytes()
    return fields


def create_movie_index(r: valkey.Valkey) -> None:
    schema = ["title", "TEXT", "overview", "TEXT", "tagline", "TEXT"]
    for name in TAG_FIELDS:
        schema += [f"{name}_tags", "TAG", "SEPARATOR", ","]
    schema += ["original_language", "TAG", "imdb_id", "TAG", "certification_us", "TAG", "status", "TAG"]
    for name in NUMERIC:
        schema += [name, "NUMERIC"]
    schema += ["embedding", "VECTOR", "HNSW", "6", "TYPE", "FLOAT32", "DIM", str(dimensions()), "DISTANCE_METRIC", "COSINE"]
    r.execute_command("FT.CREATE", "idx:movies", "ON", "HASH", "PREFIX", "1", "movie:", "SCHEMA", *schema)


def create_watch_index(r: valkey.Valkey) -> None:
    r.execute_command(
        "FT.CREATE", "idx:watch", "ON", "HASH", "PREFIX", "1", "user:", "SCHEMA",
        "user_id", "NUMERIC", "tmdb_id", "TAG", "imdb_id", "TAG", "rating", "NUMERIC",
        "watched_at", "NUMERIC", "genres_tags", "TAG", "SEPARATOR", ",",
    )


def wait_for_index(r: valkey.Valkey, name: str) -> dict:
    while True:
        info = r.execute_command("FT.INFO", name)
        info = dict(zip(info[0::2], info[1::2]))
        state = info.get(b"backfill_in_progress", info.get(b"indexing", b"0"))
        if str(state, "ascii") in ("0", "False"):
            return info
        time.sleep(2)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, help="load only the N most-voted movies (and their watches)")
    parser.add_argument("--skip-watch", action="store_true", help="load movies only")
    parser.add_argument("--batch", type=int, default=1_000)
    args = parser.parse_args()

    r = client()
    r.ping()
    ids = selected_ids(args.limit)
    vectors, row = embeddings(ids)
    started = time.monotonic()
    loaded = 0
    genres_by_id = {}
    for batch in movie_batches(ids=ids):
        pipe = r.pipeline(transaction=False)
        for movie in batch:
            pipe.hset(f"movie:{movie['id']}", mapping=movie_fields(movie, vectors, row))
            genres_by_id[movie["id"]] = ",".join(split(movie["genres"], "genres"))
            loaded += 1
            if loaded % args.batch == 0:
                pipe.execute()
                pipe = r.pipeline(transaction=False)
        pipe.execute()
    print(f"movies: {loaded:,} in {time.monotonic() - started:.0f}s", flush=True)

    started = time.monotonic()
    create_movie_index(r)
    info = wait_for_index(r, "idx:movies")
    print(f"idx:movies: {int(info.get(b'num_docs', 0)):,} documents indexed in {time.monotonic() - started:.0f}s")

    if args.skip_watch:
        return
    started = time.monotonic()
    watches = 0
    for batch in watch_batches(ids=ids):
        pipe = r.pipeline(transaction=False)
        for w in batch:
            key = f"user:{{{w['user_id']}}}:watch:{w['watch_seq']}"
            fields = {"user_id": w["user_id"], "tmdb_id": w["tmdb_id"], "rating": f"{w['rating']:.1f}",
                      # Naive UTC datetime from Parquet: timegm, not timestamp() (local time).
                      "watched_at": calendar.timegm(w["watched_at"].timetuple()),
                      "genres_tags": genres_by_id.get(w["tmdb_id"], "")}
            if w["imdb_id"]:
                fields["imdb_id"] = w["imdb_id"]
            pipe.hset(key, mapping=fields)
        pipe.execute()
        watches += len(batch)
    print(f"watches: {watches:,} in {time.monotonic() - started:.0f}s", flush=True)
    started = time.monotonic()
    create_watch_index(r)
    info = wait_for_index(r, "idx:watch")
    print(f"idx:watch: {int(info.get(b'num_docs', 0)):,} documents indexed in {time.monotonic() - started:.0f}s")
    print(f"used_memory: {r.info('memory')['used_memory_human']}")


if __name__ == "__main__":
    main()
