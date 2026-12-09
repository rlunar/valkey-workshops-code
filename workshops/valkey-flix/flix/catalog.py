"""The movie catalog: load it from the TMDB dataset, and read it for the app.

Layout (all written by `load`):

  flix:movie:<tmdb id>   HASH   title, year, overview, tagline, genres, runtime,
                                vote_average, vote_count, popularity, poster_path,
                                director, cast (first five), certification, imdb_id
  flix:popular           ZSET   member = tmdb id, score = TMDB popularity
  flix:genre:<slug>      SET    tmdb ids in that genre
  flix:genres            HASH   slug -> genre name
  flix:titles            ZSET   "<lowercase title>|<id>", all at score 0, for prefix search
  flix:catalog           HASH   how many movies, from which dataset, when
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import keys
from .recorder import Valkey, as_map

CARD_FIELDS = ["title", "year", "vote_average", "poster_path"]
DETAIL_FIELDS = [
    "title", "year", "release_date", "overview", "tagline", "genres", "runtime", "vote_average",
    "vote_count", "popularity", "poster_path", "director", "cast", "certification", "imdb_id",
]
POSTER = re.compile(r"^/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)$")
TMDB_IMAGES = "https://image.tmdb.org/t/p"


def dataset_dir() -> Path:
    """Where the published dataset is; the workshop bootstrap downloads it here."""
    return Path(os.environ.get("TMDB_DATASET_DIR", "~/workshop/datasets/tmdb-movies/build/dataset")).expanduser()


def poster_url(poster_path: str | None, size: str = "w342") -> str | None:
    """TMDB's image CDN. Only well-formed paths are used, so no other URL can be built."""
    if not poster_path or not POSTER.match(poster_path) or size not in {"w185", "w342", "w500", "w780"}:
        return None
    return f"{TMDB_IMAGES}/{size}{poster_path}"


@dataclass
class Card:
    id: int
    title: str
    year: str
    score: float | None
    poster: str | None


def movie_fields(row: dict) -> dict[str, str]:
    """One dataset row as the movie hash's fields (text only, empty values left out)."""
    cast = ", ".join((row.get("cast") or "").split(", ")[:5])
    release = row.get("release_date")
    fields = {
        "title": row.get("title"),
        "year": str(release.year) if release else None,
        "release_date": str(release) if release else None,
        "overview": row.get("overview"),
        "tagline": row.get("tagline"),
        "genres": row.get("genres"),
        "runtime": row.get("runtime"),
        "vote_average": row.get("vote_average"),
        "vote_count": row.get("vote_count"),
        "popularity": row.get("popularity"),
        "poster_path": row.get("poster_path"),
        "director": row.get("director"),
        "cast": cast or None,
        "certification": row.get("certification_us"),
        "imdb_id": row.get("imdb_id"),
    }
    return {k: str(v) for k, v in fields.items() if v not in (None, "")}


def load(client, limit: int = 5000, batch_size: int = 500, progress=None) -> int:
    """Write the `limit` most-voted released movies that have a poster. Rerunning replaces them."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from glide_sync import Batch

    columns = ["id", "title", "release_date", "overview", "tagline", "genres", "runtime", "vote_average",
               "vote_count", "popularity", "poster_path", "director", "cast", "certification_us", "imdb_id", "status"]
    table = pq.read_table(dataset_dir() / "movies.parquet", columns=columns)
    table = table.filter(pc.and_(pc.equal(table["status"], "Released"), pc.is_valid(table["poster_path"])))
    order = pc.sort_indices(table, sort_keys=[("vote_count", "descending"), ("id", "ascending")])
    rows = pc.take(table, order[:limit]).to_pylist()

    # Start from an empty catalog so a smaller --limit leaves no old movies behind.
    old = client.custom_command(["SMEMBERS", "flix:genre-keys"]) or []
    client.custom_command(["DEL", keys.POPULAR, keys.TITLES, keys.GENRES, keys.CATALOG, "flix:genre-keys", *old])

    genres: dict[str, str] = {}
    for start in range(0, len(rows), batch_size):
        batch = Batch(is_atomic=False)
        for row in rows[start:start + batch_size]:
            movie_id = row["id"]
            batch.custom_command(["DEL", keys.movie(movie_id)])
            fields = movie_fields(row)
            batch.custom_command(["HSET", keys.movie(movie_id), *[x for kv in fields.items() for x in kv]])
            batch.custom_command(["ZADD", keys.POPULAR, str(row["popularity"] or 0), str(movie_id)])
            batch.custom_command(["ZADD", keys.TITLES, "0", keys.title_member(row["title"], movie_id)])
            for name in (row["genres"] or "").split(", "):
                if name:
                    genres[keys.slug(name)] = name
                    batch.custom_command(["SADD", keys.genre(keys.slug(name)), str(movie_id)])
        client.exec(batch, raise_on_error=True)
        if progress:
            progress(min(start + batch_size, len(rows)), len(rows))

    if genres:
        client.custom_command(["HSET", keys.GENRES, *[x for kv in sorted(genres.items()) for x in kv]])
        client.custom_command(["SADD", "flix:genre-keys", *[keys.genre(s) for s in genres]])
    client.custom_command(["HSET", keys.CATALOG, "movies", str(len(rows)), "genres", str(len(genres)),
                           "source", "Kaggle alanvourch/tmdb-movies-daily-updates (TMDB + IMDb)",
                           "loaded_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())])
    return len(rows)


# --- Reading ---------------------------------------------------------------

def info(v: Valkey) -> dict:
    return as_map(v.run("HGETALL", keys.CATALOG))


def cards(v: Valkey, ids: list) -> list[Card]:
    """Card fields for many movies in one round trip (a pipeline of HMGETs)."""
    ids = [int(i) for i in ids if str(i).isdigit()]
    replies = v.pipeline([["HMGET", keys.movie(i), *CARD_FIELDS] for i in ids])
    out = []
    for movie_id, reply in zip(ids, replies):
        if not reply or reply[0] is None:
            continue  # not in the catalog (for example a lesson's id 999)
        title, year, score, poster = reply
        out.append(Card(movie_id, title, year or "", float(score) if score else None, poster_url(poster)))
    return out


def details(v: Valkey, movie_id: int) -> dict | None:
    reply = v.run("HMGET", keys.movie(movie_id), *DETAIL_FIELDS)
    if not reply or reply[0] is None:
        return None
    return {k: val for k, val in zip(DETAIL_FIELDS, reply) if val is not None}


def popular(v: Valkey, count: int = 20) -> list[int]:
    return [int(m) for m in v.run("ZRANGE", keys.POPULAR, 0, count - 1, "REV")]


def genre_names(v: Valkey) -> dict[str, str]:
    return as_map(v.run("HGETALL", keys.GENRES))


def popular_in_genre(v: Valkey, slug: str, count: int = 20) -> list[int]:
    """The genre's movies ordered by popularity: intersect the set with the sorted set.

    WEIGHTS 1 0 keeps the popularity score and ignores the set's implicit score of 1.
    """
    reply = v.run("ZINTER", 2, keys.POPULAR, keys.genre(slug), "WEIGHTS", 1, 0)
    return [int(m) for m in reversed(reply[-count:])]


def search(v: Valkey, text: str, count: int = 12) -> list[int]:
    """Titles that start with `text`, in alphabetical order, from one ZRANGE BYLEX."""
    prefix = text.casefold().strip()
    if not prefix or any(c in prefix for c in "[]()"):
        return []
    # The range ends at prefix + byte 0xFF, which sorts after every UTF-8 continuation.
    start = f"[{prefix}".encode()
    members = v.run("ZRANGE", keys.TITLES, start, start + b"\xff", "BYLEX", "LIMIT", 0, count)
    return [i for i in (keys.parse_title_member(m) for m in members) if i is not None]
