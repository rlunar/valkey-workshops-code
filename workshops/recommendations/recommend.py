"""Because you watched ...": personal recommendations from the two indexes.

1. idx:watch  the user's most recent highly rated watches (the seeds) and
              everything they have already watched
2. movie:<id> each seed's embedding, read straight from its hash
3. idx:movies KNN from each seed's vector, filtered to the seed's main genre
              and to movies with enough votes to be worth recommending
4. the application removes watched movies and duplicates, keeps the closest
"""

from __future__ import annotations

from dataclasses import dataclass

from common import MOVIE_PREFIX, escape_tag, text
from history import user_history, watched_ids
from search import knn, movie_vector


@dataclass
class Row:
    seed: str
    title: str
    year: str
    distance: float
    votes: str


def because_you_watched(client, user_id: int, *, seeds: int = 3, per_seed: int = 5, min_votes: int = 200) -> list[Row]:
    _, recent = user_history(client, user_id, min_rating=4.0, limit=seeds)
    if not recent:
        return []
    seen = watched_ids(client, user_id)
    rows: list[Row] = []
    picked: set[str] = set()
    for _, watch in recent:
        seed_key = f"{MOVIE_PREFIX}{watch['tmdb_id']}"
        seed_title = text(client.hget(seed_key, "title"))
        genre = watch.get("primary_genre")
        query = f"@vote_count:[{min_votes} +inf]"
        if genre:
            query = f"@genres_tags:{{{escape_tag(genre)}}} {query}"
        # Ask for extra candidates: some are already watched or picked for another seed.
        _, candidates = knn(client, movie_vector(client, int(watch["tmdb_id"])), k=per_seed * 4,
                            query=query, fields=["title", "release_year", "vote_count", "distance"])
        kept = 0
        for key, fields in candidates:
            tmdb_id = key.removeprefix(MOVIE_PREFIX)
            if tmdb_id in seen or key in picked:
                continue
            picked.add(key)
            rows.append(Row(seed_title, fields.get("title", ""), fields.get("release_year", ""),
                            float(fields.get("distance", "nan")), fields.get("vote_count", "")))
            kept += 1
            if kept == per_seed:
                break
    return rows
