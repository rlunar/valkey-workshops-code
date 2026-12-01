"""Unit tests for the pure parts of the performance-testing workshop (no Valkey needed)."""

import json
import random
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import load_catalog  # noqa: E402
import size  # noqa: E402
import workload  # noqa: E402
from common import info_fields, latency_row, percentile  # noqa: E402


def test_percentile_is_nearest_rank():
    samples = list(range(1, 101))
    assert percentile(samples, 50) == 50
    assert percentile(samples, 99) == 99
    assert percentile(samples, 100) == 100
    assert percentile([7.0], 99.9) == 7.0


def test_latency_row_reports_the_tail():
    row = latency_row([1.0] * 990 + [50.0] * 10)
    assert row["p50"] == 1.0 and row["p99"] == 1.0 and row["p99.9"] == 50.0 and row["max"] == 50.0


def test_info_fields_skips_headers():
    assert info_fields("# Memory\r\nused_memory:100\r\nused_memory_human:100B\r\n") == {"used_memory": "100", "used_memory_human": "100B"}


def test_product_ids_are_skewed_and_in_range():
    rng = random.Random(1)
    ids = [workload.product_id(rng) for _ in range(100_000)]
    assert min(ids) >= 0 and max(ids) < workload.CATALOG
    share = sum(i < 156 for i in ids) / len(ids)
    assert 0.48 < share < 0.52  # half the views go to the 156 lowest ids


def test_product_pages_are_stable_and_sized():
    page = workload.product_page(42)
    assert page == workload.product_page(42)
    assert json.loads(page)["id"] == 42
    sizes = [len(workload.product_page(i)) for i in range(200)]
    assert 600 <= min(sizes) and max(sizes) <= 1000


def test_queries_take_a_title_word_and_a_genre():
    movies = [{"title": "The Lord of the Rings", "genres": "Fantasy, Adventure"},
              {"title": "Up", "genres": "Animation"}, {"title": "Heat", "genres": ""}]
    out = load_catalog.queries(movies, n=5)
    assert len(out) == 5
    assert set(out) <= {("rings", "Fantasy")}


def test_fields_keep_the_year_and_the_vector():
    movie = {"title": "Heat", "overview": "x", "genres": "Action, Crime", "release_date": date(1995, 12, 15),
             "vote_average": 7.9, "vote_count": 7000}
    out = load_catalog.fields(movie, b"\0" * 8)
    assert out["genres_tags"] == "Action,Crime" and out["release_year"] == "1995" and out["embedding"] == b"\0" * 8


def test_size_projection_and_reserve():
    assert size.projected_bytes(1000, 1_000_000) == 1e9
    assert size.with_reserve(75, 25) == 100
    assert size.parse_plan(["product=10", "movie=5"]) == {"product": 10, "movie": 5}
    with pytest.raises(SystemExit):
        size.parse_plan(["orders=10"])
    assert size.human(1536) == "1.5 KB"


def test_queries_skip_stop_words():
    out = load_catalog.queries([{"title": "This Is Spinal Tap", "genres": "Comedy"}, {"title": "With These", "genres": "Drama"}], n=3)
    assert set(out) == {("spinal", "Comedy")}
