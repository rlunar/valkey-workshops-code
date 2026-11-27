"""Generate a synthetic streaming-service watch history: build/dataset/users.parquet
and build/dataset/watch_history.parquet.

No real user data is involved. Each user gets 1-3 favorite genres and a
long-tailed number of watches (log-normal, median ~30). Each watch picks a
released movie with at least --min-votes TMDB votes: 60% from the user's favorite
genres, 40% from the whole pool, weighted by sqrt(popularity) x log(1 + vote_count). Ratings (0.5-5.0
stars) follow the movie's TMDB vote_average, plus a favorite-genre bonus and
per-user bias and noise. A fixed seed makes every build identical.

Usage: uv run --locked python synth_watch.py [--users 100000] [--seed 7]
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

BUILD = Path(__file__).resolve().parent / "build"
END = np.datetime64("2026-11-26T00:00:00", "s")


def pool(movies: pa.Table, min_votes: int) -> pa.Table:
    keep = pc.and_(
        pc.and_(pc.equal(movies["status"], "Released"), pc.greater_equal(movies["vote_count"], min_votes)),
        pc.and_(pc.is_valid(movies["genres"]), pc.is_valid(movies["release_date"])),
    )
    return movies.filter(keep)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--users", type=int, default=100_000)
    parser.add_argument("--min-votes", type=int, default=20)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    rng = np.random.default_rng(args.seed)
    started = time.monotonic()

    movies = pq.read_table(BUILD / "dataset" / "movies.parquet",
                           columns=["id", "imdb_id", "status", "vote_count", "vote_average", "popularity",
                                    "genres", "release_date"])
    candidates = pool(movies, args.min_votes)
    ids = candidates["id"].to_numpy()
    imdb = candidates["imdb_id"]
    votes = candidates["vote_average"].to_numpy()
    released = candidates["release_date"].cast(pa.timestamp("s")).to_numpy()
    # TMDB popularity is current buzz; vote_count is all-time reach. Blend both so
    # classics are watched as well as this month's releases.
    weight = np.sqrt(np.maximum(candidates["popularity"].to_numpy(), 0.01)) * np.log1p(candidates["vote_count"].to_numpy())
    genre_lists = [g.split(", ") for g in candidates["genres"].to_pylist()]
    genres = sorted({g for gl in genre_lists for g in gl})
    genre_index = {g: i for i, g in enumerate(genres)}
    members = [[] for _ in genres]
    for movie, gl in enumerate(genre_lists):
        for g in gl:
            members[genre_index[g]].append(movie)
    members = [np.array(m) for m in members]
    # Cumulative weights per pool: 0..len(genres)-1 are genre pools, the last one is everything.
    pools = members + [np.arange(len(ids))]
    cdfs = [np.cumsum(weight[p]) for p in pools]
    genre_freq = np.array([weight[m].sum() for m in members])
    genre_freq /= genre_freq.sum()

    # Users: 1-3 favorite genres in proportion to how watched each genre is.
    favorites_count = rng.integers(1, 4, args.users)
    favorites = [rng.choice(len(genres), size=k, replace=False, p=genre_freq) for k in favorites_count]
    bias = rng.normal(0, 0.4, args.users)
    watches = np.clip(np.round(rng.lognormal(np.log(30), 0.9, args.users)), 3, 500).astype(int)

    user = np.repeat(np.arange(1, args.users + 1, dtype=np.int32), watches)
    total = len(user)
    # Which pool each draw comes from: a favorite genre (60%) or the whole catalog (40%).
    from_favorite = rng.random(total) < 0.6
    pick = np.array([favorites[u - 1][rng.integers(len(favorites[u - 1]))] for u in user]) if total else np.array([])
    which = np.where(from_favorite, pick, len(genres))
    movie = np.empty(total, dtype=np.int64)
    for p in range(len(pools)):
        mask = which == p
        if mask.any():
            draws = rng.random(mask.sum()) * cdfs[p][-1]
            movie[mask] = pools[p][np.searchsorted(cdfs[p], draws, side="right").clip(max=len(pools[p]) - 1)]

    # One watch per user and movie: keep the first draw.
    order = np.lexsort((np.arange(total), movie, user))
    user, movie = user[order], movie[order]
    first = np.ones(len(user), dtype=bool)
    first[1:] = (user[1:] != user[:-1]) | (movie[1:] != movie[:-1])
    user, movie = user[first], movie[first]

    favorite_sets = [set(f) for f in favorites]
    likes = np.array([any(genre_index[g] in favorite_sets[u - 1] for g in genre_lists[m]) for u, m in zip(user, movie)])
    stars = votes[movie] / 2 + np.where(likes, 0.4, -0.2) + bias[user - 1] + rng.normal(0, 0.6, len(user))
    rating = np.clip(np.round(stars * 2) / 2, 0.5, 5.0).astype(np.float32)
    # Watched between max(release, 2015-01-01) and the dataset date, skewed to recent.
    start = np.maximum(released[movie], np.datetime64("2015-01-01T00:00:00", "s"))
    span = (END - start).astype(np.int64).clip(min=86_400)
    watched_at = start + (span * np.sqrt(rng.random(len(user)))).astype("timedelta64[s]")

    # Per-user watch sequence numbers in time order.
    order = np.lexsort((watched_at, user))
    user, movie, rating, watched_at = user[order], movie[order], rating[order], watched_at[order]
    boundaries = np.r_[0, np.flatnonzero(user[1:] != user[:-1]) + 1]
    seq = np.arange(len(user)) - np.repeat(boundaries, np.diff(np.r_[boundaries, len(user)]))

    out = BUILD / "dataset"
    history = pa.table({
        "user_id": pa.array(user, pa.int32()),
        "watch_seq": pa.array(seq, pa.int32()),
        "tmdb_id": pa.array(ids[movie], pa.int64()),
        "imdb_id": imdb.take(pa.array(movie)),
        "rating": pa.array(rating, pa.float32()),
        "watched_at": pa.array(watched_at, pa.timestamp("s")),
    })
    pq.write_table(history, out / "watch_history.parquet", compression="zstd", row_group_size=500_000)
    users = pa.table({
        "user_id": pa.array(np.arange(1, args.users + 1), pa.int32()),
        "favorite_genres": pa.array([[genres[g] for g in f] for f in favorites], pa.list_(pa.string())),
        "watch_count": pa.array(np.bincount(user, minlength=args.users + 1)[1:], pa.int32()),
    })
    pq.write_table(users, out / "users.parquet", compression="zstd")
    print(f"candidate movies: {len(ids):,} (released, >= {args.min_votes} votes, with genres and date)")
    print(f"users: {args.users:,}; watches: {len(user):,}; median per user "
          f"{int(np.median(users['watch_count'].to_numpy()))}; {time.monotonic() - started:.0f}s")
    print(f"watch_history.parquet: {(out / 'watch_history.parquet').stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
