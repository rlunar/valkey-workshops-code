"""Every key Valkey Flix reads or writes, in one place.

Two prefixes, so the app never changes what a lesson's commands reply:

  flix:   the app's own data. `load_catalog.py` writes the catalog; the app writes
          your activity (plays, rentals, your list) when you click.
  ds:     the Core data structures lessons' keys. The app only reads them, and
          each panel names the lesson that creates them.
"""

from __future__ import annotations

import re

USER = 42  # the lessons' user; the app plays the same person

# --- Catalog (load_catalog.py) ---------------------------------------------
CATALOG = "flix:catalog"          # HASH   when and what was loaded
POPULAR = "flix:popular"          # ZSET   movie id -> TMDB popularity
TITLES = "flix:titles"            # ZSET   "<lowercase title>|<id>" at score 0, for prefix search
GENRES = "flix:genres"            # HASH   genre slug -> genre name


def movie(movie_id: int | str) -> str:
    return f"flix:movie:{movie_id}"   # HASH   one movie's columns


def genre(slug: str) -> str:
    return f"flix:genre:{slug}"       # SET    movie ids in a genre


# --- Your activity in the app ----------------------------------------------
MY_LIST = f"flix:user:{USER}:list"            # SET     movies you saved
MY_RECENT = f"flix:user:{USER}:recent"        # LIST    newest play first, capped at 20
MY_RENTALS = f"flix:user:{USER}:rentals"      # HASH    one field per rental, each with its own TTL
TRENDING = "flix:trending"                    # ZSET    plays per movie, from Play clicks
PLAYBACK = "flix:events:playback"             # STREAM  play events, capped at about 1,000


def views(movie_id: int | str) -> str:
    return f"flix:views:movie:{movie_id}"     # STRING  integer counter


def viewers(movie_id: int | str, day: str) -> str:
    return f"flix:uniq:movie:{movie_id}:{day}"  # HyperLogLog of user ids


# --- Lesson keys (read only) -----------------------------------------------
class Lesson:
    PROMO = "ds:promo:banner"                       # lesson 1
    TITLE = "ds:movie:{id}:title"                   # lessons 1-3
    VIEWS = "ds:views:movie:{id}"                   # lessons 4-5
    LOCK = "ds:lock:encode:{id}"                    # lesson 5
    TAGLINE = "ds:tagline:{id}"                     # lesson 6
    MOVIE = "ds:movie:{id}"                         # lesson 7
    RENTALS = f"ds:user:{USER}:rentals"             # lesson 8
    PLAYBACK_SETTINGS = "ds:playback"               # lessons 9-10
    RECENT = f"ds:user:{USER}:recent"               # lesson 11
    QUEUE = f"ds:user:{USER}:queue"                 # lesson 11
    JOBS = "ds:jobs:encode"                         # lesson 12
    GENRE_SCIFI = "ds:genre:scifi"                  # lesson 13
    WATCHED = f"ds:user:{USER}:watched"             # lesson 13
    TOP_WEEK = "ds:top:week"                        # lessons 14-15
    ACTIVE_DAY = "ds:active:2026-11-27"             # lesson 16
    UNIQUE = "ds:uniq:movie:{id}:2026-11-27"        # lesson 17
    EVENTS = "ds:events:playback"                   # lessons 20-21
    VIEWS_STREAM = "ds:events:views"                # lessons 22-23
    STREAMS_LEFT = f"ds:account:{USER}:streams-left"  # lessons 26-28
    DEVICES = f"ds:account:{USER}:devices"          # lessons 26-28


def slug(name: str) -> str:
    """'Science Fiction' -> 'science-fiction'."""
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")


def title_member(title: str, movie_id: int | str) -> str:
    """Sorted-set member for prefix search: lowercase so 'mat' finds 'The Matrix'."""
    return f"{title.casefold()}|{movie_id}"


def parse_title_member(member: str) -> int | None:
    _, _, movie_id = member.rpartition("|")
    return int(movie_id) if movie_id.isdigit() else None
