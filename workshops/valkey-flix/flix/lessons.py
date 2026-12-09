"""What the Core data structures lessons built, read without changing anything.

Each function reads one lesson's keys and returns None when the key does not
exist yet, so the app can say which lesson fills a panel.
"""

from __future__ import annotations

from . import keys
from .keys import Lesson
from .recorder import Valkey, as_map, with_scores


def promo(v: Valkey) -> tuple[str, int] | None:
    """Lesson 1: a banner with a TTL. Returns (text, seconds left; -1 = no TTL)."""
    text, ttl = v.pipeline([["GET", Lesson.PROMO], ["TTL", Lesson.PROMO]])
    return (text, int(ttl)) if text is not None else None


def trending(v: Valkey, count: int = 10) -> list[tuple[int, float]] | None:
    """Lessons 14-15: plays per movie this week, highest first."""
    reply = v.run("ZRANGE", Lesson.TOP_WEEK, 0, count - 1, "REV", "WITHSCORES")
    rows = [(int(m), s) for m, s in with_scores(reply) if m.isdigit()]
    return rows or None


def recent(v: Valkey) -> list[int] | None:
    """Lesson 11: recently watched, newest first."""
    reply = v.run("LRANGE", Lesson.RECENT, 0, 19)
    return [int(m) for m in reply if m.isdigit()] or None


def queue(v: Valkey) -> list[int] | None:
    """Lesson 11: the watch queue, next movie first."""
    reply = v.run("LRANGE", Lesson.QUEUE, 0, 19)
    return [int(m) for m in reply if m.isdigit()] or None


def scifi(v: Valkey) -> list[int] | None:
    """Lesson 13: the lesson's small science fiction set."""
    reply = v.run("SMEMBERS", Lesson.GENRE_SCIFI)
    return sorted(int(m) for m in reply if m.isdigit()) or None


def movie_facts(v: Valkey, movie_id: int) -> dict:
    """Everything the lessons stored about one movie, in one round trip."""
    i = movie_id
    title, views, lock_owner, lock_ttl, tagline, movie, watched, unique = v.pipeline([
        ["GET", Lesson.TITLE.format(id=i)],                       # lessons 1-3
        ["GET", Lesson.VIEWS.format(id=i)],                       # lessons 4-5
        ["GET", Lesson.LOCK.format(id=i)],                        # lesson 5
        ["TTL", Lesson.LOCK.format(id=i)],
        ["GET", Lesson.TAGLINE.format(id=i)],                     # lesson 6
        ["HGETALL", Lesson.MOVIE.format(id=i)],                   # lesson 7
        ["SISMEMBER", Lesson.WATCHED, i],                         # lesson 13
        ["PFCOUNT", Lesson.UNIQUE.format(id=i)],                  # lesson 17
    ])
    facts = {}
    if title is not None:
        facts["title (lessons 1-3)"] = title
    if views is not None:
        facts["views (lessons 4-5)"] = views
    if lock_owner is not None:
        facts["encoding lock (lesson 5)"] = f"held by {lock_owner}, {lock_ttl} s left"
    if tagline is not None:
        facts["tagline (lesson 6)"] = tagline
    movie = as_map(movie) if movie else {}
    if movie:
        facts["movie hash (lesson 7)"] = ", ".join(f"{k}={val}" for k, val in movie.items())
    if watched:
        facts["watched (lesson 13)"] = "yes"
    if unique:
        facts["unique viewers on 2026-11-27 (lesson 17)"] = f"about {unique}"
    return facts


def rental(v: Valkey, movie_id: int) -> tuple[str, int] | None:
    """Lesson 8: a rental field with its own TTL. Returns (quality, seconds left; -1 = none)."""
    field = f"movie:{movie_id}"
    quality, ttl = v.pipeline([["HGET", Lesson.RENTALS, field], ["HTTL", Lesson.RENTALS, "FIELDS", 1, field]])
    if quality is None:
        return None
    return quality, int(ttl[0]) if ttl else -1


def playback_settings(v: Valkey, movie_id: int) -> dict | None:
    """Lessons 9-10: settings inherited down /movies/premium/4k/<id>, deepest wins."""
    if not int(v.run("EXISTS", Lesson.PLAYBACK_SETTINGS)):
        return None
    reply = v.run("PHPREFIXES", Lesson.PLAYBACK_SETTINGS, f"/movies/premium/4k/{movie_id}", "WITHVALUES")
    settings: dict[str, str] = {}
    # Reply: [[path, [field, value, ...]], ...] from the deepest stored path to the shallowest.
    for entry in reply or []:
        if isinstance(entry, list) and len(entry) == 2:
            for name, value in as_map(entry[1]).items():
                settings.setdefault(name, value)  # keep the deepest value of each field
    return settings or None


def account(v: Valkey) -> dict:
    """Lessons 12, 16, 20-23, 26-28: the numbers in the account sidebar."""
    streams_left, devices, active, jobs, events = v.pipeline([
        ["GET", Lesson.STREAMS_LEFT],
        ["SMEMBERS", Lesson.DEVICES],
        ["BITCOUNT", Lesson.ACTIVE_DAY],
        ["LLEN", Lesson.JOBS],
        ["XLEN", Lesson.EVENTS],
    ])
    out = {}
    if streams_left is not None:
        out["Streams left (lessons 26-28)"] = streams_left
    if devices:
        out["Devices (lessons 26-28)"] = ", ".join(sorted(devices))
    if active:
        out["Active users on 2026-11-27 (lesson 16)"] = active
    if jobs:
        out["Encoding jobs waiting (lesson 12)"] = jobs
    if events:
        out["Playback events (lessons 20-21)"] = events
    try:
        groups = v.run("XINFO", "GROUPS", Lesson.VIEWS_STREAM)
    except Exception:
        groups = []  # the stream does not exist before lesson 22
    for g in groups or []:
        g = as_map(g)
        out[f"Group {g.get('name')} (lessons 22-23)"] = f"{g.get('pending')} pending, lag {g.get('lag')}"
    return out
