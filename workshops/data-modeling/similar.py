"""Movies like this one: vector search on idx:dm:movies, plain and with a filter.

  uv run python similar.py [--movie 603] [--genre Action] [--year-from 1999]

The query vector is the stored embedding of the movie (1,024 FLOAT32, 4 KB of binary data), read
with HGET and sent as a parameter of FT.SEARCH. Plain structures have no command for "nearest by
meaning": a set or a sorted set orders by a name or a number. The second query keeps only movies
of one genre from a year on, inside the same search.
"""

from __future__ import annotations

import argparse
import asyncio

from rich.table import Table

from common import MOVIE, MOVIES_INDEX, connect, console, measure, text


def knn(k: int, filter_: str = "*") -> str:
    return f"{filter_}=>[KNN {k} @embedding $vec EF_RUNTIME 100 AS distance]"


async def search(client, vector: bytes, query: str, k: int):
    reply = await client.custom_command(["FT.SEARCH", MOVIES_INDEX, query, "PARAMS", "2", "vec", vector, "SORTBY", "distance",
                                         "RETURN", "3", "title", "release_year", "distance", "LIMIT", "0", str(k), "DIALECT", "2"])
    return [(text(f[b"title"]), text(f.get(b"release_year", b"")), float(text(f[b"distance"]))) for f in reply[1].values()]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--movie", type=int, default=603, help="the movie to find neighbours of")
    parser.add_argument("--genre", default="Action", help="genre for the filtered search")
    parser.add_argument("--year-from", type=int, default=1999, help="earliest release year for the filtered search")
    parser.add_argument("--k", type=int, default=6, help="results, the movie itself included")
    args = parser.parse_args()

    client = await connect("dm-similar")
    vector = await client.hget(f"{MOVIE}{args.movie}", "embedding")
    if not vector:
        raise SystemExit(f"{MOVIE}{args.movie} has no embedding: run load_streaming.py first")
    title = text(await client.hget(f"{MOVIE}{args.movie}", "title"))
    runs = (("nearest by meaning", knn(args.k)),
            (f"{args.genre}, from {args.year_from}", knn(args.k, f"(@genres_tags:{{{args.genre}}} @release_year:[{args.year_from} +inf])")))
    for label, query in runs:
        rows, p50, p99 = await measure(lambda query=query: search(client, vector, query, args.k), 100)
        table = Table(title=f"Movies like {title!r}: {label} (p50 {p50:.2f} ms, p99 {p99:.2f} ms)")
        for column in ("title", "year", "distance"):
            table.add_column(column, justify="right" if column == "distance" else "left")
        for name, year, distance in rows:
            table.add_row(name, year, f"{distance:.3f}")
        console.print(table)
    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
