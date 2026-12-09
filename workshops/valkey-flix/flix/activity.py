"""What the app writes when you click: always under flix:, never a lesson's ds: key."""

from __future__ import annotations

import time

from . import keys
from .recorder import Valkey, entries, with_scores

RENTAL_SECONDS = 48 * 3600


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def play(v: Valkey, movie_id: int) -> list:
    """One play updates five structures. MULTI/EXEC applies them together or not at all."""
    i = str(movie_id)
    return v.pipeline([
        ["INCR", keys.views(i)],                                     # counter (lesson 5)
        ["LREM", keys.MY_RECENT, 0, i],                              # move to the front (lesson 11)
        ["LPUSH", keys.MY_RECENT, i],
        ["LTRIM", keys.MY_RECENT, 0, 19],
        ["ZINCRBY", keys.TRENDING, 1, i],                            # ranking (lesson 14)
        ["PFADD", keys.viewers(i, today()), f"user:{keys.USER}"],    # unique viewers (lesson 17)
        ["XADD", keys.PLAYBACK, "MAXLEN", "~", 1000, "*",            # event log (lesson 20)
         "user", keys.USER, "movie", i, "action", "play"],
    ], atomic=True)


def rent(v: Valkey, movie_id: int, quality: str = "HD") -> None:
    """A rental is one hash field with its own 48-hour TTL (lesson 8)."""
    v.run("HSETEX", keys.MY_RENTALS, "EX", RENTAL_SECONDS, "FIELDS", 1, f"movie:{movie_id}", quality)


def toggle_list(v: Valkey, movie_id: int) -> bool:
    """Add to or remove from My list (a set, lesson 13). Returns True when now in the list."""
    if int(v.run("SISMEMBER", keys.MY_LIST, movie_id)):
        v.run("SREM", keys.MY_LIST, movie_id)
        return False
    v.run("SADD", keys.MY_LIST, movie_id)
    return True


def mine(v: Valkey, movie_id: int) -> dict:
    """Your numbers for one movie: views, in My list, rental left, unique viewers today."""
    i = str(movie_id)
    views, listed, rental_ttl, unique = v.pipeline([
        ["GET", keys.views(i)],
        ["SISMEMBER", keys.MY_LIST, i],
        ["HTTL", keys.MY_RENTALS, "FIELDS", 1, f"movie:{i}"],
        ["PFCOUNT", keys.viewers(i, today())],
    ])
    left = int(rental_ttl[0]) if rental_ttl else -2
    return {"views": int(views or 0), "listed": bool(listed), "rental_left": left if left > 0 else None,
            "unique_today": int(unique or 0)}


def recent(v: Valkey) -> list[int]:
    return [int(m) for m in v.run("LRANGE", keys.MY_RECENT, 0, 19) if m.isdigit()]


def my_list(v: Valkey) -> list[int]:
    return sorted(int(m) for m in v.run("SMEMBERS", keys.MY_LIST) if m.isdigit())


def trending(v: Valkey, count: int = 10) -> list[tuple[int, float]]:
    reply = v.run("ZRANGE", keys.TRENDING, 0, count - 1, "REV", "WITHSCORES")
    return [(int(m), s) for m, s in with_scores(reply) if m.isdigit()]


def events(v: Valkey, count: int = 8) -> list[tuple[str, dict]]:
    """The newest play events, newest first."""
    return entries(v.run("XREVRANGE", keys.PLAYBACK, "+", "-", "COUNT", count))
