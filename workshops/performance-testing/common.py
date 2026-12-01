"""Shared pieces of the performance-testing workshop: the connection, the key names, and percentiles.

Every key this module writes starts with perf:, so cleanup.py can remove all of them:

  perf:product:<id>      STRING, a product page as JSON (cache-aside, EX 300)
  perf:session:<id>      HASH, a shopper's session (EXPIRE 1800)
  perf:top-products      SORTED SET, product views
  perf:bm:...            whatever valkey-benchmark writes in lessons 2 to 4
  perf:movie:<tmdb_id>   HASH, a movie with its embedding (lessons 5 and 6)
"""

from __future__ import annotations

import math
import os
from collections.abc import Sequence

from dotenv import load_dotenv
from glide import GlideClient, GlideClientConfiguration, Logger, LogLevel, NodeAddress, ServerCredentials
from rich.console import Console

PREFIX = "perf:"
PRODUCTS = f"{PREFIX}product:"
SESSIONS = f"{PREFIX}session:"
TOP = f"{PREFIX}top-products"
MOVIES = f"{PREFIX}movie:"
MOVIES_INDEX = "idx:perf:movies"
DIMENSIONS = 1024

console = Console(emoji=False)
# Slow replies are what this module measures; keep GLIDE's warnings about them out of the tables.
Logger.set_logger_config(LogLevel.ERROR)


async def connect(name: str, timeout_ms: int = 5000) -> GlideClient:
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


def percentile(sorted_samples: Sequence[float], p: float) -> float:
    """The nearest-rank percentile: the smallest sample with at least p% of the samples at or below it."""
    if not sorted_samples:
        return float("nan")
    rank = max(1, math.ceil(p / 100 * len(sorted_samples)))
    return sorted_samples[rank - 1]


def latency_row(samples_ms: list[float]) -> dict[str, float]:
    """p50, p95, p99, p99.9 and max of a list of latencies in milliseconds."""
    s = sorted(samples_ms)
    return {"p50": percentile(s, 50), "p95": percentile(s, 95), "p99": percentile(s, 99),
            "p99.9": percentile(s, 99.9), "max": s[-1] if s else float("nan")}


def text(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


def info_fields(reply) -> dict[str, str]:
    """INFO's "field:value" lines as a dict."""
    out = {}
    for line in text(reply).splitlines():
        if ":" in line and not line.startswith("#"):
            name, _, value = line.partition(":")
            out[name] = value.strip()
    return out
