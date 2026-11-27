# Recommendations with Valkey Search

Movie search and "Because you watched ..." recommendations on the
[TMDB movies dataset](../../datasets/tmdb-movies/), with Valkey Search in
`valkey/valkey-bundle:9.2-alpine` and native GLIDE (`valkey-glide-sync`). The
Workshop Studio guide module walks through every command; this README is the
short reference.

## Setup

```bash
uv python install 3.13
uv sync --locked
uv run python setup_env.py         # private .env with the provisioned Valkey password
uv run python load_data.py         # 250,000 most-voted movies and 4.48 million watches (~3 min)
uv run python movies.py index      # create idx:movies and idx:watch, wait for the backfill (~2 min)
```

`load_data.py` reads the Parquet files in `TMDB_DATASET_DIR` (default
`~/workshop/datasets/tmdb-movies/build/dataset`; the workshop bootstrap downloads them there).
`--limit N` loads a different number of movies. With the default 250,000 and
both indexes, Valkey uses about 7.4 GB.

Semantic search embeds the phrase with Ollama and
[`qwen3-embedding:0.6b`](https://ollama.com/library/qwen3-embedding), the same
model as the catalog vectors (`ollama pull qwen3-embedding:0.6b`).

## Commands

Every command prints the Valkey commands it sends and their latency
(`SHOW_COMMANDS=0` hides them).

| Command | What it shows |
|---|---|
| `movies.py info` | documents and state of both indexes |
| `movies.py search "time travel"` | full-text search, most-voted first |
| `movies.py suggest Inter` | title prefix search (type-ahead) |
| `movies.py browse --genre Comedy --language fr --min-rating 7 --min-votes 500` | TAG and NUMERIC filters |
| `movies.py similar 603` | "more like The Matrix": KNN on the movie's own vector |
| `movies.py semantic "a heist that goes wrong in a casino" --filter '@vote_count:[1000 +inf]'` | embed a phrase, hybrid filter + KNN |
| `movies.py history 42` | one user's recent watches |
| `movies.py single-slot 42` | how long a per-user index takes to build |
| `movies.py cap` / `cap --set 10000000` | FT.AGGREGATE's 100,000-document cap |
| `movies.py genres` | watches and average rating per genre (FT.AGGREGATE) |
| `movies.py trending` | most watched: FT.AGGREGATE vs the `movies:watch_count` sorted set |
| `movies.py recommend 42` | "Because you watched ..." |
| `movies.py watch 42 27205` | record a watch; it is searchable immediately |

## Files

| File | Contents |
|---|---|
| `load_data.py` | bulk load with GLIDE batches |
| `indexes.py` | `FT.CREATE` schemas, backfill wait, `FT.INFO` |
| `search.py` | text, prefix, filters, KNN, hybrid and semantic search |
| `history.py` | watch history, per-user index timing, aggregations, trending |
| `recommend.py` | the "Because you watched ..." pipeline |
| `movies.py` | the command-line entry point |
| `common.py` | key names, reply parsing and the command log |
| `valkey_client_manager.py` | one GLIDE client per process, settings from `.env` |

Run the unit tests with `uv run --locked --group test python -m pytest -q tests`.
