# Data modeling: Valkey Search or plain data structures?

Files for the guide's Data modeling module (`content/19-data-modeling`). One streaming
service (10,000 movies, 344,162 watches by 20,000 users, from the workshop's TMDB dataset)
is stored once, and the same questions are answered with sets and sorted sets and with
Valkey Search.

Python 3.13, uv and the workshop's `valkey-bundle` container are required.

```bash
uv sync --locked
uv run python setup_env.py       # private .env (0600) with the instance's Valkey password
uv run python load_streaming.py  # about 15 seconds
uv run python compare.py top     # a question, answered both ways
uv run python cleanup.py         # remove every dm: key and index, restore the setting
```

| File | What it does |
| --- | --- |
| `load_streaming.py` | loads the movies, watches, genre and per-user sets, sorted sets and the two indexes; records the memory each index added |
| `compare.py` | asks `lookup`, `member`, `intersection`, `top` or `filters` both ways; prints the answers, whether they match, and p50 and p99 |
| `similar.py` | "movies like this one": vector search, plain and with a genre and year filter |
| `cost.py` | the memory each way holds, and the writes per second of a new watch with and without the index and structures |
| `cleanup.py` | drops `idx:dm:movies` and `idx:dm:watch`, deletes `dm:*`, restores `search.max-nonvector-search-results-fetched` to 100000 |
| `common.py` | the connection, the key names and the timing helpers |

## Keys

| Key | Type | Read by |
| --- | --- | --- |
| `dm:movie:<id>` | hash: title, tmdb_id, genres_tags, release_year, vote_average, vote_count, overview, embedding | both |
| `dm:watch:<user>:<seq>` | hash: user_id, tmdb_id, rating, watched_at, primary_genre | Search (`idx:dm:watch`) |
| `dm:genre:<name>` | set of movie ids | plain |
| `dm:seen:<user>` | set of movie ids the user watched | plain |
| `dm:views` | sorted set, movie id to number of watches | plain |
| `dm:years`, `dm:ratings` | sorted sets, movie id to release year and vote average | plain |

## Settings and limits

Lesson 4 raises `search.max-nonvector-search-results-fetched` (default 100000) so that
`FT.AGGREGATE` reads all 344,162 watches; with the default it silently groups only the first
100,000 and returns wrong counts. `cleanup.py` restores it.

Tests: `uv run --group test python -m pytest -q tests`.
