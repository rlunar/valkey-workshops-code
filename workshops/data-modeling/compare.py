"""Ask one question of the streaming service both ways, and compare the answers and the time.

  uv run python compare.py QUESTION [--repeat 200]

  lookup        the page of movie 603                       HGETALL            against  FT.SEARCH on a numeric field
  member        has user 42 watched movie 9598?             SISMEMBER          against  FT.SEARCH on two numeric fields
  intersection  how many movies are Action and Crime?       SINTERCARD         against  FT.SEARCH on two tags
  top           the 10 most watched movies                  ZRANGE ... REV     against  FT.AGGREGATE ... GROUPBY
  filters       Dramas of 1990-1999 rated 7.5 or more       ZINTERSTORE, ZRANGEBYSCORE and a filter in the program
                                                            against  FT.SEARCH with three filters

Each way runs --repeat times, one after the other on one connection. The program prints each way's
answer in short form, whether the two answers are the same, and the p50 and p99 of the calls in
milliseconds, measured from the program. Every Search call asks for the same count or ids as the
plain one, so the answers can be compared. (Ties in `top` are ordered by movie id, highest first,
which is what the sorted set does for equal scores when the ids have the same number of digits.)
"""

from __future__ import annotations

import argparse
import asyncio

from glide import RangeByIndex
from rich.table import Table

from common import GENRE, MOVIE, MOVIES_INDEX, RATINGS, SEEN, VIEWS, WATCH_INDEX, YEARS, connect, console, measure, text

USER, MOVIE_ID, WATCHED_ID = 42, 603, 9598  # movie 603 is The Matrix; user 42 has watched movie 9598


def search_total(reply) -> int:
    return int(reply[0])


def search_ids(reply, prefix: str = MOVIE) -> list[int]:
    """The ids of an FT.SEARCH reply: [total, {key: {field: value}}] (GLIDE returns RESP3 maps)."""
    return [int(text(k).removeprefix(prefix)) for k in reply[1]]


# ---- the five questions: (title, plain way, Search way), each returning a comparable answer ----------

async def lookup_plain(c):
    page = await c.hgetall(f"{MOVIE}{MOVIE_ID}")
    return text(page[b"title"])


async def lookup_search(c):
    reply = await c.custom_command(["FT.SEARCH", MOVIES_INDEX, f"@tmdb_id:[{MOVIE_ID} {MOVIE_ID}]", "RETURN", "1", "title"])
    return text(next(iter(reply[1].values()))[b"title"])


async def member_plain(c):
    return bool(await c.sismember(f"{SEEN}{USER}", str(WATCHED_ID)))


async def member_search(c):
    reply = await c.custom_command(["FT.SEARCH", WATCH_INDEX, f"@user_id:[{USER} {USER}] @tmdb_id:[{WATCHED_ID} {WATCHED_ID}]", "LIMIT", "0", "0"])
    return search_total(reply) > 0


async def intersection_plain(c):
    return await c.custom_command(["SINTERCARD", "2", f"{GENRE}Action", f"{GENRE}Crime"])


async def intersection_search(c):
    reply = await c.custom_command(["FT.SEARCH", MOVIES_INDEX, "@genres_tags:{Action} @genres_tags:{Crime}", "LIMIT", "0", "0"])
    return search_total(reply)


async def top_plain(c):
    rows = await c.zrange_withscores(VIEWS, RangeByIndex(0, 9), reverse=True)
    return [(int(text(k)), int(v)) for k, v in rows.items()]


async def top_search(c):
    reply = await c.custom_command(["FT.AGGREGATE", WATCH_INDEX, "*", "GROUPBY", "1", "@tmdb_id", "REDUCE", "COUNT", "0", "AS", "views",
                                    "SORTBY", "4", "@views", "DESC", "@tmdb_id", "DESC", "MAX", "10"])
    return [(int(text(row[b"tmdb_id"])), int(text(row[b"views"]))) for row in reply]


async def filters_plain(c):
    """Genre and year range with two structures; the rating filter has no structure left, so the program does it."""
    await c.custom_command(["ZINTERSTORE", "dm:tmp:filters", "2", f"{GENRE}Drama", YEARS, "WEIGHTS", "0", "1"])
    ids = await c.custom_command(["ZRANGEBYSCORE", "dm:tmp:filters", "1990", "1999"])
    ratings = await c.zmscore(RATINGS, ids)
    await c.unlink(["dm:tmp:filters"])
    return sorted(int(text(i)) for i, r in zip(ids, ratings) if r is not None and r >= 7.5)


async def filters_search(c):
    reply = await c.custom_command(["FT.SEARCH", MOVIES_INDEX, "@genres_tags:{Drama} @release_year:[1990 1999] @vote_average:[7.5 +inf]",
                                    "NOCONTENT", "LIMIT", "0", "10000"])
    return sorted(search_ids(reply))


QUESTIONS = {
    "lookup": ("The page of movie 603", lookup_plain, lookup_search),
    "member": (f"Has user {USER} watched movie {WATCHED_ID}?", member_plain, member_search),
    "intersection": ("How many movies are Action and Crime?", intersection_plain, intersection_search),
    "top": ("The 10 most watched movies", top_plain, top_search),
    "filters": ("Dramas of 1990-1999 rated 7.5 or more", filters_plain, filters_search),
}


def short(answer) -> str:
    if isinstance(answer, list):
        return f"{len(answer)} items, first {answer[0]}" if answer else "0 items"
    return str(answer)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("question", choices=QUESTIONS)
    parser.add_argument("--repeat", type=int, default=200, help="calls per way")
    args = parser.parse_args()

    title, plain, search = QUESTIONS[args.question]
    client = await connect("dm-compare", timeout_ms=60_000)
    results = {}
    for name, way in (("plain structures", plain), ("Valkey Search", search)):
        answer, p50, p99 = await measure(lambda way=way: way(client), args.repeat)
        results[name] = (answer, p50, p99)
    await client.close()

    table = Table(title=title)
    for column in ("way", "answer", "p50 ms", "p99 ms"):
        table.add_column(column, justify="left" if column in ("way", "answer") else "right")
    for name, (answer, p50, p99) in results.items():
        table.add_row(name, short(answer), f"{p50:.3f}", f"{p99:.3f}")
    console.print(table)
    same = results["plain structures"][0] == results["Valkey Search"][0]
    console.print("same answer: " + ("yes" if same else f"NO\n  plain  {results['plain structures'][0]}\n  search {results['Valkey Search'][0]}"))
    plain_p50, search_p50 = results["plain structures"][1], results["Valkey Search"][1]
    console.print(f"Search p50 is {search_p50 / plain_p50:,.1f} times the plain p50")


if __name__ == "__main__":
    asyncio.run(main())
