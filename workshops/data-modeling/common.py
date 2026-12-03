"""Shared pieces of the data-modeling workshop: the connection, the key names, and timing.

One streaming service, stored once and read two ways. Every key starts with dm:

  dm:movie:<tmdb_id>        HASH   a movie: title, tmdb_id, genres_tags, release_year, vote_average,
                                   vote_count, overview, embedding (1024 x FLOAT32)
  dm:watch:<user>:<seq>     HASH   one watch: user_id, tmdb_id, rating, watched_at, primary_genre
  dm:genre:<name>           SET    ids of the movies of a genre              (plain structure)
  dm:seen:<user>            SET    ids of the movies a user has watched      (plain structure)
  dm:views                  ZSET   movie id -> number of watches             (plain structure)
  dm:years, dm:ratings      ZSET   movie id -> release year, vote average    (plain structures)
  idx:dm:movies             Valkey Search index over dm:movie:
  idx:dm:watch              Valkey Search index over dm:watch:
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

from dotenv import load_dotenv
from glide import GlideClient, GlideClientConfiguration, Logger, LogLevel, NodeAddress, ServerCredentials
from rich.console import Console

PREFIX = "dm:"
MOVIE = "dm:movie:"
WATCH = "dm:watch:"
GENRE = "dm:genre:"
SEEN = "dm:seen:"
VIEWS = "dm:views"
YEARS = "dm:years"
RATINGS = "dm:ratings"
MOVIES_INDEX = "idx:dm:movies"
WATCH_INDEX = "idx:dm:watch"
DIMENSIONS = 1024

console = Console(emoji=False)
Logger.set_logger_config(LogLevel.ERROR)


def dataset_dir() -> Path:
    """Where the published dataset files are; the workshop bootstrap downloads them here."""
    return Path(os.environ.get("TMDB_DATASET_DIR", "~/workshop/datasets/tmdb-movies/build/dataset")).expanduser()


async def connect(name: str, timeout_ms: int = 10_000) -> GlideClient:
    """One GLIDE client for the Valkey Bundle, from .env (VALKEY_HOST, VALKEY_PORT, VALKEY_PASSWORD)."""
    load_dotenv(os.environ.get("WORKSHOP_ENV_FILE", ".env"), override=False)
    password = os.environ.get("VALKEY_PASSWORD")
    config = GlideClientConfiguration(
        [NodeAddress(os.environ.get("VALKEY_HOST", "127.0.0.1"), int(os.environ.get("VALKEY_PORT", "16379")))],
        credentials=ServerCredentials(password=password, username=os.environ.get("VALKEY_USERNAME", "default"))
        if password else None,
        request_timeout=timeout_ms,
        client_name=name,
    )
    return await GlideClient.create(config)


def text(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def pairs(reply) -> dict[str, object]:
    """A flat [name, value, ...] reply, or a map, as a dict with text keys."""
    if isinstance(reply, dict):
        return {text(k): v for k, v in reply.items()}
    return {text(k): v for k, v in zip(reply[::2], reply[1::2])}


def info_fields(reply) -> dict[str, str]:
    out = {}
    for line in text(reply).splitlines():
        if ":" in line and not line.startswith("#"):
            name, _, value = line.partition(":")
            out[name] = value.strip()
    return out


def percentile(sorted_samples: Sequence[float], p: float) -> float:
    if not sorted_samples:
        return float("nan")
    return sorted_samples[max(1, math.ceil(p / 100 * len(sorted_samples))) - 1]


async def measure(run: Callable[[], Awaitable[object]], repeats: int) -> tuple[object, float, float]:
    """Run an async call `repeats` times, one after the other: (the last result, p50 ms, p99 ms)."""
    samples, result = [], None
    for _ in range(repeats):
        start = time.perf_counter()
        result = await run()
        samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    return result, percentile(samples, 50), percentile(samples, 99)
