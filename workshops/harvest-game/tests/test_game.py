"""Offline checks for the Harvest world and the board's score encoding."""

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harvest.board import _pairs, day_board, decode, encode, week_board  # noqa: E402
from harvest.world import HEIGHT, WIDTH, World  # noqa: E402


def test_the_world_is_repeatable_and_grows():
    first, second = World(seed=3), World(seed=3)
    for world in (first, second):
        world.add_bots(200)
        for _ in range(50):
            world.tick()
    assert [s.population for s in first.settlements.values()] == [s.population for s in second.settlements.values()]
    assert sum(s.population for s in first.settlements.values()) > 200 * 10
    assert len(first.resources) == first.resources_count  # every resource taken respawned


def test_settlements_stay_on_the_map_and_do_not_overlap_much():
    world = World(seed=5)
    world.add_bots(300)
    for _ in range(100):
        world.tick()
    for s in world.settlements.values():
        assert 0 <= s.x <= WIDTH + 1 and 0 <= s.y <= HEIGHT + 1
    settlements = list(world.settlements.values())
    overlaps = sum(1 for i, a in enumerate(settlements) for b in settlements[i + 1:]
                   if math.hypot(a.x - b.x, a.y - b.y) < (a.radius + b.radius) * 0.5)
    assert overlaps < 5


def test_a_human_steers():
    world = World(seed=1)
    me = world.add_human("you")
    x = me.x
    me.steer = (1.0, 0.0)
    world.tick()
    assert me.x > x and world.add_human("you") is me


def test_scores_break_ties_by_time_and_keep_the_population():
    early, late = encode(120, 10.0), encode(120, 500.0)
    assert early > late > encode(119, 0.0)
    assert decode(early) == decode(late) == 120


def test_zrange_replies_parse_in_rank_order():
    assert _pairs({b"bot:0002": 12.5, b"bot:0001": 11.9}) == [("bot:0002", 12.5), ("bot:0001", 11.9)]
    assert _pairs([b"a", b"2", b"b", b"1"]) == [("a", 2.0), ("b", 1.0)]


def test_key_names_keep_one_game_in_one_slot():
    from datetime import date
    assert day_board(date(2026, 11, 30)) == "game:{h1}:board:2026-11-30"
    assert week_board(date(2026, 11, 30)) == "game:{h1}:week:2026-11-30"
