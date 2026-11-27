"""Watch history on idx:watch: one user's history, catalog-wide analytics and trending."""

from __future__ import annotations

import time

from common import (
    MOVIE_PREFIX,
    WATCH_COUNTS,
    WATCH_INDEX,
    WATCH_PREFIX,
    aggregate_reply,
    console,
    pairs,
    run,
    search_reply,
    text,
)

HISTORY_FIELDS = ["tmdb_id", "rating", "watched_at", "primary_genre"]
CAP_SETTING = "search.max-nonvector-search-results-fetched"


def user_history(client, user_id: int, *, min_rating: float = 0.5, limit: int = 10):
    """A user's most recent watches, from the global index filtered on user_id."""
    query = f"@user_id:[{user_id} {user_id}] @rating:[{min_rating} 5]"
    return search_reply(run(client, "FT.SEARCH", WATCH_INDEX, query, "RETURN", str(len(HISTORY_FIELDS)), *HISTORY_FIELDS,
                            "SORTBY", "watched_at", "DESC", "LIMIT", "0", str(limit)))


def watched_ids(client, user_id: int) -> set[str]:
    """Every movie the user watched; LIMIT is above the largest history (about 1,200)."""
    _, rows = search_reply(run(client, "FT.SEARCH", WATCH_INDEX, f"@user_id:[{user_id} {user_id}]",
                               "RETURN", "1", "tmdb_id", "LIMIT", "0", "10000"))
    return {fields["tmdb_id"] for _, fields in rows}


def single_slot_index(client, user_id: int) -> tuple[float, int]:
    """Create a per-user index over user:{<id>}:watch:*, time its backfill, then drop it.

    Returns (seconds until ready, documents). The backfill scans every key in the
    database to find the user's few dozen, so the cost grows with the keyspace.
    """
    index = f"idx:user:{{{user_id}}}:history"
    run(client, "FT.CREATE", index, "ON", "HASH", "PREFIX", "1", f"{WATCH_PREFIX}{{{user_id}}}:watch:",
        "SCHEMA", "tmdb_id", "TAG", "rating", "NUMERIC", "watched_at", "NUMERIC")
    started = time.monotonic()
    try:
        # Poll quietly: FT.INFO every 50 ms would flood the command log.
        while (details := pairs(client.custom_command(["FT.INFO", index]))).get("state") != "ready":
            time.sleep(0.05)
        return time.monotonic() - started, int(details.get("num_docs", 0))
    finally:
        run(client, "FT.DROPINDEX", index)


def result_cap(client) -> int:
    reply = run(client, "CONFIG", "GET", CAP_SETTING)
    return int(text(reply[1] if isinstance(reply, list) else next(iter(reply.values()))))


def set_result_cap(client, value: int) -> None:
    run(client, "CONFIG", "SET", CAP_SETTING, str(value))


def top_genres(client, *, limit: int = 10):
    """Watches per primary genre, with the average rating, across every user."""
    return aggregate_reply(run(client, "FT.AGGREGATE", WATCH_INDEX, "*",
                               "GROUPBY", "1", "@primary_genre",
                               "REDUCE", "COUNT", "0", "AS", "watches",
                               "REDUCE", "AVG", "1", "@rating", "AS", "avg_rating",
                               "SORTBY", "2", "@watches", "DESC", "LIMIT", "0", str(limit)))


def aggregated_watches(client) -> int:
    """How many watch documents FT.AGGREGATE actually grouped: the sum over every genre."""
    rows = aggregate_reply(run(client, "FT.AGGREGATE", WATCH_INDEX, "*", "GROUPBY", "1", "@primary_genre",
                               "REDUCE", "COUNT", "0", "AS", "watches", "LIMIT", "0", "1000"))
    return sum(int(float(row["watches"])) for row in rows)


def most_watched_aggregate(client, *, since: int, limit: int = 10):
    """Most-watched movies since a Unix time, computed from the watch documents."""
    return aggregate_reply(run(client, "FT.AGGREGATE", WATCH_INDEX, f"@watched_at:[{since} +inf]",
                               "GROUPBY", "1", "@tmdb_id", "REDUCE", "COUNT", "0", "AS", "watches",
                               "SORTBY", "2", "@watches", "DESC", "LIMIT", "0", str(limit)))


def most_watched_counter(client, *, limit: int = 10) -> list[tuple[str, int]]:
    """Most-watched movies of all time, read from the movies:watch_count sorted set."""
    reply = run(client, "ZRANGE", WATCH_COUNTS, "0", str(limit - 1), "REV", "WITHSCORES")
    if isinstance(reply, dict):
        return [(text(k), int(float(v))) for k, v in reply.items()]
    return [(text(reply[i]), int(float(text(reply[i + 1])))) for i in range(0, len(reply), 2)]


def record_watch(client, user_id: int, tmdb_id: int, rating: float, seq: int) -> None:
    """What the application does on every watch: write the document and bump the counter."""
    from common import watch_key

    genres = text(client.hget(f"{MOVIE_PREFIX}{tmdb_id}", "genres_tags"))
    run(client, "HSET", watch_key(user_id, seq), "user_id", str(user_id), "tmdb_id", str(tmdb_id),
        "rating", f"{rating:.1f}", "watched_at", str(int(time.time())),
        "genres_tags", genres, "primary_genre", genres.split(",")[0] if genres else "")
    run(client, "ZINCRBY", WATCH_COUNTS, "1", str(tmdb_id))
    console.print(f"Recorded user {user_id} watching movie:{tmdb_id}")
