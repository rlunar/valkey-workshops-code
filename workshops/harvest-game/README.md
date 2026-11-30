# Harvest: a live game against 1,000 bots, with its leaderboard in Valkey

Runnable game for the guide's Leaderboards module (`content/07-leaderboards`).
Every player is a settlement that gathers food, wood and stone on an open map;
gathering grows its population, which is the score. There is no combat:
settlements that touch push each other apart, and resources respawn. You play in
the browser against 1,000 bots with three strategies (greedy, wanderer, farmer).

Python 3.13 and uv are required.

```bash
uv sync --locked
uv run python setup_env.py      # private .env (0600) with the instance's Valkey password
uv run python -m harvest        # http://127.0.0.1:8086, 1,000 bots
```

On the workshop instance, open `/proxy/8086/` after your `.cloudfront.net`
address. On your own machine, start a Valkey server first with
`docker compose up -d --wait` and open `http://127.0.0.1:8086/`.

| File | What it does |
| --- | --- |
| `harvest/world.py` | the simulation: resources, settlements, bots, the tick (no Valkey, no network) |
| `harvest/board.py` | the board in Valkey: `ZADD` per tick, top 10, rank and neighbours, daily and weekly boards, `PFADD`, `PUBLISH` |
| `harvest/server.py` | FastAPI: the tick loop, the WebSocket, `/api/board`, and the Pub/Sub listener |
| `static/` | the browser client (Phaser 3.90.0, MIT, in `static/vendor`) |
| `play_bot.py` | play from the terminal, through the same WebSocket |
| `seed_history.py` | fill the six daily boards before today, for the seven-day board |
| `week_board.py` | build the seven-day board and print its top 5 |
| `bench_board.py` | time the board's operations with 100,000 players |

## Keys

| Key | Type | Holds |
| --- | --- | --- |
| `game:{h1}:board` | sorted set | this game's populations; deleted when the server starts a new game |
| `game:{h1}:board:<YYYY-MM-DD>` | sorted set | each player's best population that day (`ZADD GT`), TTL 8 days |
| `game:{h1}:week:<YYYY-MM-DD>` | sorted set | `ZUNIONSTORE … AGGREGATE MAX` of the 7 days ending that day, TTL 60 s |
| `game:{h1}:player:<id>` | hash | name and strategy |
| `game:{h1}:players:<YYYY-MM-DD>` | HyperLogLog | unique players that day |
| `game:{h1}:events` | Pub/Sub channel | the top 10 and counters, once a second |

A score is the population plus a fraction below 1 that is larger for whoever
reached that population first (`encode` in `board.py`), so ties break by time and
the integer part is always the population. `{h1}` is a hash tag: every key of one
game maps to the same cluster slot.

Settings, in `.env`: `VALKEY_HOST`, `VALKEY_PORT`, `VALKEY_PASSWORD`,
`HARVEST_GAME`, `HARVEST_BOTS`, `HARVEST_HOST` (loopback by default),
`HARVEST_PORT`.

Tests: `uv run --group test python -m pytest -q tests`.
