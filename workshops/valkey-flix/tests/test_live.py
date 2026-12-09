"""Against a real Valkey 9.2 (the Compose server): load a small catalog, then read it like the app.

Runs when FLIX_LIVE=1 and the .env (or VALKEY_* variables) points at a server, and
TMDB_DATASET_DIR holds movies.parquet. Uses its own database number 15 so it never
touches the lessons' keys.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytestmark = pytest.mark.skipif(os.environ.get("FLIX_LIVE") != "1", reason="set FLIX_LIVE=1 with a running Valkey")


@pytest.fixture(scope="module")
def v():
    os.environ.setdefault("VALKEY_DB", "15")
    from flix import catalog
    from flix.recorder import Valkey
    from valkey_client_manager import ValkeyClientManager

    if not (catalog.dataset_dir() / "movies.parquet").exists():
        pytest.skip("no TMDB dataset")
    with ValkeyClientManager(default_port=16379) as manager:
        manager.client.custom_command(["FLUSHDB"])
        assert catalog.load(manager.client, limit=200) == 200
        yield Valkey(manager.client)
        manager.client.custom_command(["FLUSHDB"])


def test_catalog_rows_and_search(v):
    from flix import catalog

    assert catalog.info(v)["movies"] == "200"
    ids = catalog.popular(v, 10)
    assert len(ids) == 10
    cards = catalog.cards(v, ids)
    assert len(cards) == 10 and all(c.poster.startswith("https://image.tmdb.org/") for c in cards)
    assert catalog.details(v, 603)["title"] == "The Matrix"
    assert 603 in catalog.search(v, "the matrix")
    genre = catalog.popular_in_genre(v, "science-fiction", 5)
    assert genre and set(genre) <= set(map(int, v.run("SMEMBERS", "flix:genre:science-fiction")))


def test_play_updates_five_structures_in_one_transaction(v):
    from flix import activity

    before = activity.mine(v, 603)["views"]
    activity.play(v, 603)
    activity.rent(v, 603)
    mine = activity.mine(v, 603)
    assert mine["views"] == before + 1 and mine["unique_today"] == 1
    assert 47 * 3600 < mine["rental_left"] <= 48 * 3600
    assert activity.recent(v)[0] == 603 and activity.trending(v)[0][0] == 603
    assert activity.events(v)[0][1]["movie"] == "603"
    assert "MULTI" in v.calls[-3].command or any("MULTI" in c.command for c in v.calls)


def test_lesson_panels_are_empty_until_the_lessons_run(v):
    from flix import lessons

    assert lessons.trending(v) is None and lessons.recent(v) is None and lessons.promo(v) is None
    assert lessons.playback_settings(v, 603) is None and lessons.account(v) == {}
    v.run("PHMSET", "ds:playback", "/movies", "FIELDS", 1, "quality", "HD", "/movies/premium/4k/603", "FIELDS", 1, "subtitles", "en")
    assert lessons.playback_settings(v, 603) == {"subtitles": "en", "quality": "HD"}
