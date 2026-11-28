"""Create, inspect and drop the workshop's Valkey Search indexes.

idx:movies  every movie:* hash: TEXT title/overview/tagline, TAG genres,
            keywords, cast, director, language, countries and ids, NUMERIC
            scores, counts and year, and an HNSW VECTOR over the embedding
idx:watch   every user:* watch hash: NUMERIC user, rating and time, TAG movie
            ids and genres, for per-user history and catalog-wide analytics
"""

from __future__ import annotations

import time

from glide_sync import TimeoutError as GlideTimeoutError

from common import (
    DIMENSIONS,
    MOVIE_PREFIX,
    MOVIES_INDEX,
    WATCH_COUNTS,
    WATCH_INDEX,
    WATCH_PREFIX,
    console,
    pairs,
    run,
    text,
)

MOVIE_SCHEMA = [
    "title", "TEXT", "overview", "TEXT", "tagline", "TEXT",
    "genres_tags", "TAG", "SEPARATOR", ",",
    "keywords_tags", "TAG", "SEPARATOR", ",",
    "cast_tags", "TAG", "SEPARATOR", ",",
    "director_tags", "TAG", "SEPARATOR", ",",
    "production_countries_tags", "TAG", "SEPARATOR", ",",
    "spoken_languages_tags", "TAG", "SEPARATOR", ",",
    "original_language", "TAG", "imdb_id", "TAG", "certification_us", "TAG", "status", "TAG",
    "vote_average", "NUMERIC", "vote_count", "NUMERIC", "popularity", "NUMERIC",
    "runtime", "NUMERIC", "revenue", "NUMERIC", "budget", "NUMERIC",
    "imdb_rating", "NUMERIC", "imdb_votes", "NUMERIC", "release_year", "NUMERIC",
    # HNSW: approximate nearest neighbours in a layered graph. M (links per node)
    # and EF_CONSTRUCTION trade memory and build time for recall; these are the defaults.
    "embedding", "VECTOR", "HNSW", "10", "TYPE", "FLOAT32", "DIM", str(DIMENSIONS),
    "DISTANCE_METRIC", "COSINE", "M", "16", "EF_CONSTRUCTION", "200",
]

WATCH_SCHEMA = [
    "user_id", "NUMERIC", "tmdb_id", "TAG", "imdb_id", "TAG",
    "rating", "NUMERIC", "watched_at", "NUMERIC",
    "genres_tags", "TAG", "SEPARATOR", ",", "primary_genre", "TAG",
]


def exists(client, index: str) -> bool:
    return index.encode() in {name if isinstance(name, bytes) else name.encode() for name in run(client, "FT._LIST")}


def create(client, index: str, prefix: str, schema: list[str]) -> None:
    if exists(client, index):
        console.print(f"{index} already exists")
        return
    run(client, "FT.CREATE", index, "ON", "HASH", "PREFIX", "1", prefix, "SCHEMA", *schema)


def create_all(client) -> None:
    create(client, MOVIES_INDEX, MOVIE_PREFIX, MOVIE_SCHEMA)
    create(client, WATCH_INDEX, WATCH_PREFIX, WATCH_SCHEMA)


def info(client, index: str) -> dict[str, str]:
    return pairs(run(client, "FT.INFO", index))


def wait(client, index: str, poll_seconds: float = 10.0) -> dict[str, str]:
    """Poll FT.INFO until the background backfill has indexed every existing key.

    Polls every second and reports progress every `poll_seconds`.
    """
    started = reported = time.monotonic()
    while True:
        try:
            details = pairs(client.custom_command(["FT.INFO", index]))
        except GlideTimeoutError:
            # The backfill can keep Valkey busy for longer than one request timeout.
            console.print(f"{index}: Valkey is busy, waiting")
            continue
        if details.get("state") == "ready" or details.get("backfill_in_progress") == "0":
            console.print(f"{index}: {int(details.get('num_docs', 0)):,} documents, ready after "
                          f"{time.monotonic() - started:.0f} s")
            return details
        if time.monotonic() - reported >= poll_seconds:
            reported = time.monotonic()
            percent = float(details.get("backfill_complete_percent", 0)) * 100
            console.print(f"{index}: backfill {percent:.0f}%, {int(details.get('num_docs', 0)):,} documents so far")
        time.sleep(1)


def drop(client, index: str) -> None:
    """FT.DROPINDEX removes the index only; the hashes stay."""
    if exists(client, index):
        run(client, "FT.DROPINDEX", index)


def summary(client, index: str) -> dict[str, str]:
    details = info(client, index)
    keep = ("index_name", "num_docs", "num_records", "state", "backfill_complete_percent", "hash_indexing_failures")
    return {k: text(details.get(k)) for k in keep if k in details}


def delete_keys(client, *, count: int = 5000) -> int:
    """UNLINK every movie, watch and counter key, a SCAN page at a time.

    SCAN visits the keyspace in small steps and UNLINK frees memory in the
    background, so other clients keep being served while millions of keys go.
    """
    deleted = 0
    for pattern in (f"{MOVIE_PREFIX}*", f"{WATCH_PREFIX}{{*}}:watch:*", WATCH_COUNTS):
        cursor = "0"
        while True:
            cursor, keys = client.custom_command(["SCAN", cursor, "MATCH", pattern, "COUNT", str(count)])
            cursor = text(cursor)
            if keys:
                deleted += int(client.custom_command(["UNLINK", *keys]))
            if cursor == "0":
                break
    return deleted
