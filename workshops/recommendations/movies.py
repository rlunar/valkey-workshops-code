"""Movie search and recommendations with Valkey Search: one command per workshop step.

Every command prints the Valkey commands it sends (set SHOW_COMMANDS=0 to hide
them) and the time each reply took. Run `uv run python movies.py <command> -h`
for a command's options.

  index                     create idx:movies and idx:watch, wait for the backfill
  info                      document counts and state of both indexes
  search WORDS              full-text search on title, overview and tagline
  suggest PREFIX            title type-ahead
  browse [filters]          tag and numeric filters, sorted
  similar TMDB_ID           "more like this" vector search, optionally filtered
  semantic WORDS            embed a phrase with Ollama, then vector search
  history USER_ID           a user's recent watches
  single-slot USER_ID       time a per-user index (create, backfill, drop)
  genres                    FT.AGGREGATE: watches and average rating per genre
  cap                       show how many documents FT.AGGREGATE really grouped
  trending                  most watched: FT.AGGREGATE vs a sorted-set counter
  recommend USER_ID         "Because you watched ..."
  watch USER_ID TMDB_ID     record a new watch, as the application would
  clean                     drop both indexes and delete every key this workshop loaded
"""

from __future__ import annotations

import argparse
import time

from common import WATCH_COUNTS, console, show
from valkey_client_manager import ValkeyClientManager


def movie_rows(rows):
    return [{"tmdb_id": key.removeprefix("movie:"), **fields} for key, fields in rows]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    commands.add_parser("index", help="create both indexes and wait for the backfill")
    commands.add_parser("info", help="index document counts and state")
    p = commands.add_parser("search", help="full-text search")
    p.add_argument("words")
    p = commands.add_parser("suggest", help="title prefix search")
    p.add_argument("prefix")
    p = commands.add_parser("browse", help="filter the catalog")
    p.add_argument("--genre")
    p.add_argument("--language", help="original language code, e.g. fr, ja, ko")
    p.add_argument("--min-rating", type=float)
    p.add_argument("--min-votes", type=int)
    p.add_argument("--years", type=int, nargs=2, metavar=("FROM", "TO"))
    p.add_argument("--sort", default="vote_count", help="NUMERIC field to sort by, descending")
    for name, helptext in (("similar", "movies like TMDB_ID"), ("semantic", "vector search from a phrase")):
        p = commands.add_parser(name, help=helptext)
        p.add_argument("tmdb_id" if name == "similar" else "words", type=int if name == "similar" else str)
        p.add_argument("-k", type=int, default=10)
        p.add_argument("--filter", default="*", help="filter expression, e.g. '@genres_tags:{Comedy}'")
        p.add_argument("--ef-runtime", type=int, help="HNSW candidates kept during the search (default 10)")
    p = commands.add_parser("history", help="a user's recent watches")
    p.add_argument("user_id", type=int)
    p.add_argument("--min-rating", type=float, default=0.5)
    p = commands.add_parser("single-slot", help="time a per-user index")
    p.add_argument("user_id", type=int)
    commands.add_parser("genres", help="watches per genre")
    p = commands.add_parser("cap", help="FT.AGGREGATE's document cap")
    p.add_argument("--set", type=int, help="change search.max-nonvector-search-results-fetched")
    p = commands.add_parser("trending", help="most watched")
    p.add_argument("--days", type=int, default=30)
    p = commands.add_parser("recommend", help="Because you watched ...")
    p.add_argument("user_id", type=int)
    p = commands.add_parser("watch", help="record a watch")
    p.add_argument("user_id", type=int)
    p.add_argument("tmdb_id", type=int)
    p.add_argument("--rating", type=float, default=4.5)
    commands.add_parser("clean", help="drop the indexes and delete the workshop's keys")
    args = parser.parse_args()

    # Valkey can pause for many seconds right after FT.CREATE over millions of keys; wait for it.
    with ValkeyClientManager(default_port=16379, request_timeout_ms=30_000, connection_timeout_ms=60_000) as manager:
        dispatch(manager.client, args)


def dispatch(client, args) -> None:
    import history
    import indexes
    import search
    from common import MOVIES_INDEX, WATCH_INDEX

    if args.command == "index":
        indexes.create_all(client)
        indexes.wait(client, MOVIES_INDEX)
        indexes.wait(client, WATCH_INDEX)
    elif args.command == "info":
        show([indexes.summary(client, MOVIES_INDEX), indexes.summary(client, WATCH_INDEX)],
             ["index_name", "num_docs", "state", "backfill_complete_percent", "hash_indexing_failures"], "Indexes")
    elif args.command == "search":
        total, rows = search.text_search(client, args.words)
        show(movie_rows(rows), ["tmdb_id", *search.LIST_FIELDS], f"Text search: {args.words}", total=total)
    elif args.command == "suggest":
        total, rows = search.suggest(client, args.prefix)
        show(movie_rows(rows), ["tmdb_id", "title", "release_year"], f"Titles starting with {args.prefix!r}", total=total)
    elif args.command == "browse":
        query = search.filter_query(genre=args.genre, language=args.language, min_rating=args.min_rating,
                                    min_votes=args.min_votes, years=tuple(args.years) if args.years else None)
        total, rows = search.browse(client, query, sort=args.sort)
        show(movie_rows(rows), ["tmdb_id", *search.LIST_FIELDS], f"Browse: {query}", total=total)
    elif args.command == "similar":
        title = client.hget(f"movie:{args.tmdb_id}", "title")
        _, rows = search.similar(client, args.tmdb_id, k=args.k, query=args.filter, ef_runtime=args.ef_runtime)
        show(movie_rows(rows), ["tmdb_id", *search.LIST_FIELDS, "distance"],
             f"More like {title.decode() if title else args.tmdb_id}")
    elif args.command == "semantic":
        started = time.perf_counter()
        vector = search.embed_query(args.words)
        console.print(f"[dim]embedded the query with Ollama[/dim]  [cyan]{(time.perf_counter() - started) * 1000:.0f} ms[/cyan]")
        _, rows = search.knn(client, vector, k=args.k, query=args.filter, ef_runtime=args.ef_runtime)
        show(movie_rows(rows), ["tmdb_id", *search.LIST_FIELDS, "distance"], f"Semantic search: {args.words}")
    elif args.command == "history":
        total, rows = history.user_history(client, args.user_id, min_rating=args.min_rating)
        names = search.titles(client, [f"movie:{fields['tmdb_id']}" for _, fields in rows])
        table = [{**fields, "title": names[f"movie:{fields['tmdb_id']}"],
                  "watched_at": time.strftime("%Y-%m-%d", time.gmtime(int(fields["watched_at"])))} for _, fields in rows]
        show(table, ["watched_at", "tmdb_id", "title", "primary_genre", "rating"], f"User {args.user_id}", total=total)
    elif args.command == "single-slot":
        seconds, documents = history.single_slot_index(client, args.user_id)
        console.print(f"idx:user:{{{args.user_id}}}:history indexed {documents} documents in {seconds:.1f} s, then was dropped")
    elif args.command == "genres":
        show(history.top_genres(client), ["primary_genre", "watches", "avg_rating"], "Watches per genre")
    elif args.command == "cap":
        if args.set:
            history.set_result_cap(client, args.set)
        total, _ = search.search_reply(client.custom_command(["FT.SEARCH", WATCH_INDEX, "*", "LIMIT", "0", "0"]))
        grouped = history.aggregated_watches(client)
        console.print(f"search.max-nonvector-search-results-fetched = {history.result_cap(client):,}")
        console.print(f"watch documents in idx:watch: {int(indexes.info(client, WATCH_INDEX)['num_docs']):,}; "
                      f"FT.SEARCH total: {total:,}; grouped by FT.AGGREGATE: {grouped:,}")
    elif args.command == "trending":
        since = int(time.time()) - args.days * 86_400
        rows = history.most_watched_aggregate(client, since=since)
        names = search.titles(client, [f"movie:{row['tmdb_id']}" for row in rows])
        show([{**row, "title": names[f"movie:{row['tmdb_id']}"]} for row in rows], ["tmdb_id", "title", "watches"],
             f"Most watched in the last {args.days} days (FT.AGGREGATE)")
        counters = history.most_watched_counter(client)
        names = search.titles(client, [f"movie:{member}" for member, _ in counters])
        show([{"tmdb_id": m, "title": names[f"movie:{m}"], "watches": str(n)} for m, n in counters],
             ["tmdb_id", "title", "watches"], f"Most watched of all time ({WATCH_COUNTS})")
    elif args.command == "recommend":
        import recommend

        rows = recommend.because_you_watched(client, args.user_id)
        show([{"because you watched": r.seed, "title": r.title, "year": r.year, "votes": r.votes,
               "distance": f"{r.distance:.3f}"} for r in rows],
             ["because you watched", "title", "year", "votes", "distance"], f"Recommendations for user {args.user_id}")
    elif args.command == "clean":
        indexes.drop(client, WATCH_INDEX)
        indexes.drop(client, MOVIES_INDEX)
        deleted = indexes.delete_keys(client)
        console.print(f"Deleted {deleted:,} keys")
    elif args.command == "watch":
        seq = int(time.time())
        history.record_watch(client, args.user_id, args.tmdb_id, args.rating, seq)


if __name__ == "__main__":
    main()
