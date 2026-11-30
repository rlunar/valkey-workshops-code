"""The leaderboard in Valkey: sorted sets for the boards, hashes for players, HyperLogLog for unique players.

Every command is written out with custom_command, so the code shows exactly what
the lessons send from Valkey Admin.
"""

from __future__ import annotations

import json
import math
import os
from datetime import date, timedelta
from typing import Any

from dotenv import load_dotenv
from glide import Batch, GlideClient, GlideClientConfiguration, NodeAddress, ServerCredentials

GAME = os.environ.get("HARVEST_GAME", "h1")
PREFIX = f"game:{{{GAME}}}"  # the hash tag keeps every key of one game in one cluster slot
BOARD = f"{PREFIX}:board"  # this game: the server deletes it when it starts a new one
EVENTS = f"{PREFIX}:events"  # Pub/Sub channel: the top 10, once a second
DAY_TTL = 8 * 24 * 3600  # a daily board lives 8 days, long enough for a seven-day union
TIE_SCALE = 1e7  # world seconds; the tie-break fraction stays below 1 for 115 days


def day_board(day: date) -> str:
    return f"{PREFIX}:board:{day.isoformat()}"


def week_board(day: date) -> str:
    """The seven days that end on `day`."""
    return f"{PREFIX}:week:{day.isoformat()}"


def player_key(player_id: str) -> str:
    return f"{PREFIX}:player:{player_id}"


def players_today(day: date) -> str:
    return f"{PREFIX}:players:{day.isoformat()}"


def encode(population: int, reached_at: float) -> float:
    """Score = population + a fraction that is larger for whoever reached it first.

    At equal population, the settlement that got there earlier ranks higher. The
    fraction is below 1, so the integer part is always the population.
    """
    return population + (1 - reached_at / TIE_SCALE)


def decode(score: float) -> int:
    return math.floor(score)


async def connect(*, subscribe: bool = False) -> GlideClient:
    """A GLIDE client from .env (VALKEY_HOST, VALKEY_PORT, VALKEY_PASSWORD); optionally subscribed to EVENTS."""
    load_dotenv(os.environ.get("WORKSHOP_ENV_FILE", ".env"), override=False)
    password = os.environ.get("VALKEY_PASSWORD")
    config = GlideClientConfiguration(
        [NodeAddress(os.environ.get("VALKEY_HOST", "127.0.0.1"), int(os.environ.get("VALKEY_PORT", "16379")))],
        credentials=ServerCredentials(password=password, username=os.environ.get("VALKEY_USERNAME", "default"))
        if password else None,
        request_timeout=2000,
        client_name="harvest-subscriber" if subscribe else "harvest",
        pubsub_subscriptions=GlideClientConfiguration.PubSubSubscriptions(
            channels_and_patterns={GlideClientConfiguration.PubSubChannelModes.Exact: {EVENTS}}, callback=None, context=None)
        if subscribe else None,
    )
    return await GlideClient.create(config)


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _pairs(reply: list) -> list[tuple[str, float]]:
    """[(member, score)] from a ZRANGE … WITHSCORES reply, in rank order.

    GLIDE returns RESP3 replies to custom commands as a dict {member: score}, in order.
    """
    if isinstance(reply, dict):
        return [(_text(member), float(score)) for member, score in reply.items()]
    if reply and isinstance(reply[0], list):
        return [(_text(member), float(score)) for member, score in reply]
    return [(_text(reply[i]), float(reply[i + 1])) for i in range(0, len(reply), 2)]


class Board:
    def __init__(self, client: GlideClient) -> None:
        self.client = client

    async def register(self, players: list[tuple[str, str, str]], today: date) -> None:
        """HSET each player's hash and PFADD it to today's unique players, in one round trip."""
        batch = Batch(is_atomic=False)
        for player_id, name, strategy in players:
            batch.custom_command(["HSET", player_key(player_id), "name", name, "strategy", strategy])
        batch.custom_command(["PFADD", players_today(today), *(player_id for player_id, _, _ in players)])
        batch.custom_command(["EXPIRE", players_today(today), str(DAY_TTL)])
        await self.client.exec(batch, raise_on_error=True)

    async def push(self, scores: dict[str, float], today: date) -> None:
        """One ZADD per board for every settlement that grew this tick: one round trip, not one per player."""
        if not scores:
            return
        flat = [part for member, score in scores.items() for part in (repr(score), member)]
        batch = Batch(is_atomic=False)
        batch.custom_command(["ZADD", BOARD, *flat])
        batch.custom_command(["ZADD", day_board(today), "GT", *flat])  # the day keeps each player's best, across games
        batch.custom_command(["EXPIRE", day_board(today), str(DAY_TTL), "NX"])  # set the TTL once, on the first write of the day
        await self.client.exec(batch, raise_on_error=True)

    async def new_game(self) -> None:
        await self.client.custom_command(["DEL", BOARD])

    async def top(self, count: int = 10, key: str = BOARD) -> list[tuple[str, int]]:
        reply = await self.client.custom_command(["ZRANGE", key, "0", str(count - 1), "REV", "WITHSCORES"])
        return [(member, decode(score)) for member, score in _pairs(reply)]

    async def around(self, member: str, span: int = 2, key: str = BOARD) -> tuple[int | None, list[tuple[int, str, int]]]:
        """The member's rank (1 = first) and the players just above and below it."""
        rank = await self.client.custom_command(["ZREVRANK", key, member])
        if rank is None:
            return None, []
        start = max(0, int(rank) - span)
        reply = await self.client.custom_command(["ZRANGE", key, str(start), str(int(rank) + span), "REV", "WITHSCORES"])
        return int(rank) + 1, [(start + i + 1, m, decode(s)) for i, (m, s) in enumerate(_pairs(reply))]

    async def week(self, today: date) -> str:
        """Union of the last 7 daily boards, each player's best day (AGGREGATE MAX), cached for a minute."""
        days = [day_board(today - timedelta(days=offset)) for offset in range(7)]
        destination = week_board(today)
        await self.client.custom_command(["ZUNIONSTORE", destination, str(len(days)), *days, "AGGREGATE", "MAX"])
        await self.client.custom_command(["EXPIRE", destination, "60"])
        return destination

    async def stats(self, today: date) -> dict[str, int]:
        batch = Batch(is_atomic=False)
        batch.custom_command(["ZCARD", BOARD])
        batch.custom_command(["PFCOUNT", players_today(today)])
        on_board, unique = await self.client.exec(batch, raise_on_error=True)
        return {"on_board": int(on_board), "unique_today": int(unique)}

    async def publish(self, event: dict) -> None:
        await self.client.custom_command(["PUBLISH", EVENTS, json.dumps(event, separators=(",", ":"))])
