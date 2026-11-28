"""Reply parsing and query building, without a server."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import aggregate_reply, escape_tag, search_reply, shown
from search import filter_query


def test_search_reply_reads_the_glide_mapping_shape():
    reply = [2, {b"movie:603": {b"title": b"The Matrix"}, b"movie:604": {b"title": b"The Matrix Reloaded"}}]
    assert search_reply(reply) == (2, [("movie:603", {"title": "The Matrix"}),
                                       ("movie:604", {"title": "The Matrix Reloaded"})])


def test_search_reply_reads_the_positional_shape():
    reply = [1, b"movie:862", [b"title", b"Toy Story"]]
    assert search_reply(reply) == (1, [("movie:862", {"title": "Toy Story"})])


def test_search_reply_reads_nocontent_keys():
    assert search_reply([2, b"movie:1", b"movie:2"]) == (2, [("movie:1", {}), ("movie:2", {})])


def test_search_reply_empty():
    assert search_reply([0]) == (0, [])


def test_aggregate_reply_with_and_without_a_count():
    rows = [{b"primary_genre": b"Drama", b"watches": b"19661"}]
    assert aggregate_reply(rows) == [{"primary_genre": "Drama", "watches": "19661"}]
    assert aggregate_reply([1, [b"primary_genre", b"Drama"]]) == [{"primary_genre": "Drama"}]


def test_escape_tag_escapes_spaces_and_punctuation():
    assert escape_tag("Science Fiction") == "Science\\ Fiction"
    assert escape_tag("TV Movie") == "TV\\ Movie"


def test_filter_query_combines_clauses_with_and():
    query = filter_query(genre="Science Fiction", language="fr", min_rating=7, min_votes=500, years=(2010, 2019))
    assert query == ("@genres_tags:{Science\\ Fiction} @original_language:{fr} @vote_average:[7 +inf] "
                     "@vote_count:[500 +inf] @release_year:[2010 2019]")
    assert filter_query() == "*"


def test_shown_hides_vectors_and_quotes_queries():
    assert shown(b"\x00" * 4096) == "<4096-byte FLOAT32 vector>"
    assert shown("@title:Inter*") == "'@title:Inter*'"
    assert shown("FT.SEARCH") == "FT.SEARCH"


def test_knn_clause_adds_ef_runtime_only_when_set():
    from search import knn_clause

    assert knn_clause(7) == "[KNN 7 @embedding $vector AS distance]"
    assert knn_clause(7, 100) == "[KNN 7 @embedding $vector EF_RUNTIME 100 AS distance]"
