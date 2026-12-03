"""Unit tests for the pure parts of the data-modeling workshop (no Valkey needed)."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import compare  # noqa: E402
import cost  # noqa: E402
import load_streaming  # noqa: E402
from common import info_fields, pairs, percentile  # noqa: E402


def test_genres_are_split_and_trimmed():
    assert load_streaming.genres_of("Action, Science Fiction,Crime") == ["Action", "Science Fiction", "Crime"]
    assert load_streaming.genres_of(None) == [] and load_streaming.genres_of("") == []


def test_movie_hash_has_the_fields_both_ways_read():
    movie = {"id": 603, "title": "The Matrix", "overview": "x", "genres": "Action, Science Fiction", "release_date": date(1999, 3, 30),
             "vote_average": 8.2, "vote_count": 25000}
    fields = load_streaming.movie_hash(movie, b"\0" * 8)
    assert fields["tmdb_id"] == "603" and fields["genres_tags"] == "Action,Science Fiction"
    assert fields["release_year"] == "1999" and fields["embedding"] == b"\0" * 8
    assert "embedding" not in load_streaming.movie_hash(movie, None)


def test_search_ids_reads_the_resp3_map():
    reply = [2, {b"dm:movie:603": {}, b"dm:movie:9598": {}}]
    assert compare.search_ids(reply) == [603, 9598]
    assert compare.search_total(reply) == 2


def test_short_answers():
    assert compare.short([(1726, 801), (3, 2)]) == "2 items, first (1726, 801)"
    assert compare.short([]) == "0 items" and compare.short(True) == "True"


def test_pairs_and_info_fields():
    assert pairs([b"a", 1, b"b", 2]) == {"a": 1, "b": 2} and pairs({b"a": 1}) == {"a": 1}
    assert info_fields("# Search\r\nsearch_used_memory_bytes:100\r\n") == {"search_used_memory_bytes": "100"}


def test_percentile_and_human():
    assert percentile(list(range(1, 101)), 99) == 99
    assert cost.human(1536) == "1.5 KB" and cost.human(3 * 2**20) == "3.0 MB"
