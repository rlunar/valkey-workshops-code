"""Valkey Flix without a server: keys, reply shapes, the catalog row, and HTML escaping."""

import datetime
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flix import catalog, keys, ui
from flix.catalog import Card
from flix.recorder import Valkey, as_map, decode, entries, shown, with_scores


def test_keys_keep_app_and_lesson_data_apart():
    assert keys.movie(603) == "flix:movie:603"
    assert keys.views(603).startswith("flix:")
    assert all(v.startswith("ds:") for k, v in vars(keys.Lesson).items() if k.isupper())
    assert all(getattr(keys, name).startswith("flix:") for name in ["CATALOG", "POPULAR", "TITLES", "GENRES", "MY_LIST", "MY_RECENT", "MY_RENTALS", "TRENDING", "PLAYBACK"])


def test_slug_and_title_members():
    assert keys.slug("Science Fiction") == "science-fiction"
    assert keys.slug("TV Movie") == "tv-movie"
    assert keys.title_member("The Matrix", 603) == "the matrix|603"
    assert keys.parse_title_member("the matrix|603") == 603
    assert keys.parse_title_member("x|y") is None


def test_poster_url_only_builds_tmdb_urls():
    assert catalog.poster_url("/dXNAPwY7VrqMAo51EKhhCJfaGb5.jpg") == "https://image.tmdb.org/t/p/w342/dXNAPwY7VrqMAo51EKhhCJfaGb5.jpg"
    assert catalog.poster_url("/x.jpg", "w500").endswith("/w500/x.jpg")
    for bad in [None, "", "x.jpg", "//evil.example/x.jpg", "/../x.jpg", "/x.jpg?a=1", "/x.svg", '/x.jpg" onerror="1']:
        assert catalog.poster_url(bad) is None, bad
    assert catalog.poster_url("/x.jpg", "original") is None


def test_movie_fields_are_text_without_empty_values():
    row = {"title": "The Matrix", "release_date": datetime.date(1999, 3, 31), "overview": "A hacker…", "tagline": "",
           "genres": "Action, Science Fiction", "runtime": 136, "vote_average": 8.3, "vote_count": 29292,
           "popularity": 37.7, "poster_path": "/m.jpg", "director": "Lana Wachowski, Lilly Wachowski",
           "cast": "A, B, C, D, E, F, G", "certification_us": "R", "imdb_id": "tt0133093"}
    fields = catalog.movie_fields(row)
    assert fields["year"] == "1999" and fields["release_date"] == "1999-03-31"
    assert fields["cast"] == "A, B, C, D, E" and fields["certification"] == "R"
    assert "tagline" not in fields
    assert all(isinstance(v, str) for v in fields.values())


def test_reply_shapes_from_glide_and_raw_resp():
    assert decode([b"a", {b"k": {b"x"}}]) == ["a", {"k": ["x"]}]
    assert as_map(["f", "v", "g", "w"]) == {"f": "v", "g": "w"} == as_map({"f": "v", "g": "w"})
    assert with_scores({"603": 120.0}) == [("603", 120.0)] == with_scores(["603", "120"]) == with_scores([["603", 120]])
    glide = {"1-0": [["user", "42"], ["movie", "603"]]}
    raw = [["1-0", ["user", "42", "movie", "603"]]]
    assert entries(glide) == entries(raw) == [("1-0", {"user": "42", "movie": "603"})]


def test_commands_are_shown_as_valkey_cli_takes_them():
    assert shown(["SET", "ds:promo:banner", "Movie night", "EX", 60]) == 'SET ds:promo:banner "Movie night" EX 60'
    assert shown(["ZRANGE", "k", b"[mat", b"[mat\xff"]) == 'ZRANGE k [mat "[mat\\\\xff"'


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []

    def custom_command(self, args):
        self.sent.append(args)
        return self.replies.pop(0)


def test_recorder_groups_calls_by_section_and_times_them():
    v = Valkey(FakeClient([b"OK", [b"603", b"604"]]))
    with v.section("Popular"):
        assert v.run("SET", "k", "v") == "OK"
    assert v.run("ZRANGE", keys.POPULAR, 0, 1, "REV") == ["603", "604"]
    assert [c.section for c in v.calls] == ["Popular", "App"]
    assert v.in_section("Popular")[0].command == "SET k v" and v.calls[0].ms >= 0


def test_search_uses_a_byte_range_and_rejects_range_syntax():
    fake = FakeClient([[b"the matrix|603", b"the matrix reloaded|604"]])
    assert catalog.search(Valkey(fake), "The Mat") == [603, 604]
    assert fake.sent[0][2:4] == [b"[the mat", b"[the mat\xff"]
    assert catalog.search(Valkey(FakeClient([])), "a[b") == []


def test_cards_escape_titles_and_link_only_to_movie_ids():
    html = ui.card(Card(1, '<script>alert(1)</script>', "2026", 7.5, None), badge="<b>")
    assert "<script>" not in html and "&lt;script&gt;" in html and "&lt;b&gt;" in html
    assert 'href="?movie=1"' in html
    assert "--pct:75" in html


def test_detail_escapes_every_field():
    html = ui.detail({"title": "<i>x</i>", "year": "1999", "overview": '"><img src=x onerror=1>', "poster_path": "/m.jpg",
                      "runtime": "136", "vote_average": "8.3", "vote_count": "10", "cast": "<a>", "director": "&"})
    assert "<i>x</i>" not in html and "<img src=x" not in html and "&amp;" in html
    assert "https://image.tmdb.org/t/p/w500/m.jpg" in html and "2h 16m" in html
