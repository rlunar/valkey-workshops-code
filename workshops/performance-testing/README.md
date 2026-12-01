# Performance testing: replicate your use case

Files for the guide's Performance testing module (`content/18-performance-testing`).
You measure an online shop's traffic on Valkey, replay it with `valkey-benchmark` and
GLIDE, read the latency percentiles, and project the memory a server needs.

Python 3.13, uv, Docker and the workshop's `valkey-bundle` container are required.

```bash
uv sync --locked
uv run python setup_env.py      # private .env (0600) with the instance's Valkey password
uv run python workload.py       # 20 s of a shop's traffic
./bench.sh -r 10000 -c 20 -n 200000 -q GET 'perf:bm:product:__rand_int__'
uv run python cleanup.py        # remove every perf: key and restore the settings
```

| File | What it does |
| --- | --- |
| `workload.py` | an online shop's requests: cached product pages, sessions, a view counter, the top 10, a large export |
| `bench.sh` | runs `valkey-benchmark` inside `valkey-bundle`, with the password from the container's environment; copies a `--dataset` file in |
| `load_catalog.py` | loads the 10,000 most-voted movies with embeddings under `perf:movie:`, creates `idx:perf:movies`, writes `.runtime/queries.csv` |
| `replay_knn.py` | replays KNN searches at several concurrencies and prints throughput and percentiles |
| `size.py` | projects memory per node from `MEMORY USAGE` samples, the Valkey Search memory and a reserve |
| `cleanup.py` | drops the index, deletes `perf:*`, restores `io-threads` and the command log limits |
| `common.py` | the connection, the key names and the percentile helpers |

The movie files come from the TMDB dataset the workshop instance downloads
(`TMDB_DATASET_DIR`, default `~/workshop/datasets/tmdb-movies/build/dataset`).

## Keys and settings

Every key starts with `perf:`; the index is `idx:perf:movies`. The lessons change
`io-threads`, `commandlog-execution-slower-than` and `commandlog-reply-larger-than`
on the Valkey Bundle, and run `CONFIG RESETSTAT`; `cleanup.py` restores the three
settings to their defaults (1, 10000, 1048576).

Without a command, `valkey-benchmark` runs its default tests, which write `key:*`,
`mylist` and other keys outside `perf:`. Always give it a command.

Tests: `uv run --group test python -m pytest -q tests`.
