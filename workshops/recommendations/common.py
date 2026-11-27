"""Shared pieces of the movie recommendations workshop.

Key layout (the same as datasets/tmdb-movies/loaders/valkey_load.py):

  movie:<tmdb_id>               HASH, the movie's columns as text, *_tags fields,
                                release_year, and embedding (1024 x FLOAT32 bytes)
  user:{<user_id>}:watch:<seq>  HASH, one watch; the {<user_id>} hash tag keeps a
                                user's history in one cluster slot
  movies:watch_count            SORTED SET, member tmdb_id, score = watches

Every helper that talks to Valkey goes through `run`, which prints the command
it sends and how long the reply took, so you can copy any step into valkey-cli.
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from glide_sync import Logger, LogLevel
from rich.console import Console
from rich.table import Table

MOVIES_INDEX = "idx:movies"
WATCH_INDEX = "idx:watch"
MOVIE_PREFIX = "movie:"
WATCH_PREFIX = "user:"
WATCH_COUNTS = "movies:watch_count"
DIMENSIONS = 1024

console = Console(emoji=False)
# The commands print their own latency; keep GLIDE's slow-response warnings out of the tables.
Logger.set_logger_config(LogLevel.ERROR)
SHOW_COMMANDS = os.environ.get("SHOW_COMMANDS", "1") != "0"


def dataset_dir() -> Path:
    """Where the published dataset files are; the workshop bootstrap downloads them here."""
    return Path(os.environ.get("TMDB_DATASET_DIR", "~/workshop/datasets/tmdb-movies/build/dataset")).expanduser()


def watch_key(user_id: int, seq: int) -> str:
    return f"{WATCH_PREFIX}{{{user_id}}}:watch:{seq}"


def text(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def shown(argument) -> str:
    """How an argument is printed: vectors as their size, other values quoted when needed."""
    if isinstance(argument, bytes) and len(argument) > 64:
        return f"<{len(argument)}-byte FLOAT32 vector>"
    value = text(argument)
    if not value or any(c in value for c in " \"'{}|()*@$[]"):
        return "'" + value.replace("'", "'\\''") + "'"
    return value


def run(client, *arguments):
    """Send one command through GLIDE's custom_command, print it and its latency."""
    started = time.perf_counter()
    reply = client.custom_command(list(arguments))
    elapsed = (time.perf_counter() - started) * 1000
    if SHOW_COMMANDS:
        console.print(f"[dim]> {' '.join(shown(a) for a in arguments)}[/dim]  [cyan]{elapsed:.2f} ms[/cyan]",
                      highlight=False, soft_wrap=True)
    return reply


def pairs(value) -> dict[str, str]:
    """A field list ([name, value, ...]) or mapping as a {name: value} dict of strings."""
    if isinstance(value, Mapping):
        return {text(k): text(v) for k, v in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (bytes, str)):
        return {text(value[i]): text(value[i + 1]) for i in range(0, len(value) - 1, 2)}
    return {}


def search_reply(reply) -> tuple[int, list[tuple[str, dict[str, str]]]]:
    """(total matches, [(key, fields)]) from an FT.SEARCH reply.

    With RESP2, GLIDE returns [total, {key: fields}] from Valkey Search; other
    clients return the positional form [total, key, fields, key, fields, ...].
    """
    if not reply:
        return 0, []
    total, rest = int(reply[0]), list(reply[1:])
    if len(rest) == 1 and isinstance(rest[0], Mapping):
        return total, [(text(k), pairs(v)) for k, v in rest[0].items()]
    if rest and all(isinstance(r, (bytes, str)) for r in rest):
        return total, [(text(k), {}) for k in rest]
    return total, [(text(rest[i]), pairs(rest[i + 1])) for i in range(0, len(rest) - 1, 2)]


def aggregate_reply(reply) -> list[dict[str, str]]:
    """Rows of an FT.AGGREGATE reply as dicts.

    GLIDE returns a list of mappings; other clients put a count first and
    return each row as a field list.
    """
    if not reply:
        return []
    rows = reply[1:] if isinstance(reply[0], int) else reply
    return [pairs(row) for row in rows]


def show(rows: list[dict[str, str]], columns: list[str], title: str, *, total: int | None = None) -> None:
    caption = f"{total:,} matches" if total is not None else None
    table = Table(title=title, caption=caption, title_justify="left")
    for column in columns:
        table.add_column(column, overflow="fold", max_width=60 if column in ("overview", "tagline") else None)
    for row in rows:
        table.add_row(*(row.get(column, "") for column in columns))
    console.print(table)


def escape_tag(value: str) -> str:
    """Escape spaces and punctuation in a TAG value; "|", "{" and "}" would otherwise end or split it."""
    return "".join("\\" + c if not c.isalnum() else c for c in value)
