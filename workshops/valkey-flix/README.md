# Valkey Flix

A movie streaming app in [Streamlit](https://streamlit.io/), built for the guide's
**Core data structures** module (`content/01-data-structures`). Its layout follows
[TMDB](https://www.themoviedb.org/): poster rows on the home page, a movie page with
the poster, the user score and the overview, and search by title. Every row and
number on screen is a Valkey data structure, and each panel lists the exact
commands it sent and how long each took ("Valkey commands").

| Screen | Structure | Key |
|---|---|---|
| Popular row | sorted set by TMDB popularity | `flix:popular` |
| Genre rows | set, ranked by the popularity sorted set with `ZINTER … WEIGHTS 1 0` | `flix:genre:<slug>` |
| Movie page | hash | `flix:movie:<tmdb id>` |
| Search box | sorted set, prefix range with `ZRANGE … BYLEX` | `flix:titles` |
| Play button | one `MULTI`/`EXEC`: counter, list, sorted set, HyperLogLog, stream | `flix:views:…`, `flix:user:42:recent`, `flix:trending`, `flix:uniq:…`, `flix:events:playback` |
| Rent for 48 h | hash field with its own TTL (`HSETEX`, `HTTL`) | `flix:user:42:rentals` |
| My list | set | `flix:user:42:list` |
| "From your lessons" | whatever the module's lessons created | `ds:*`, read only |

The app writes only `flix:` keys. It reads the lessons' `ds:` keys and says which
lesson fills each panel, so it never changes a reply the guide expects.

## Data

The catalog is the 5,000 most-voted released movies with a poster from the
workshop's TMDB dataset ([`datasets/tmdb-movies`](../../datasets/tmdb-movies/README.md)),
itself built from the Kaggle dataset
[The Ultimate 1Million Movies Dataset (TMDB + IMDb)](https://www.kaggle.com/datasets/alanvourch/tmdb-movies-daily-updates)
by alanvourch (Apache License 2.0). Posters load from TMDB's image server
(`https://image.tmdb.org/t/p/w342/<poster_path>`); no API key is needed.

This product uses the TMDB API but is not endorsed or certified by TMDB.
TMDB's [terms of use](https://www.themoviedb.org/api-terms-of-use) apply to its
data and images.

## Run it

On the workshop instance (Valkey Bundle on `127.0.0.1:16379`, dataset already in
`~/workshop/datasets/tmdb-movies/build/dataset`):

```bash
cd ~/workshop/workshops/valkey-flix
uv sync --locked
uv run --locked python setup_env.py      # private .env with the workshop password
uv run --locked python load_catalog.py   # about 3 seconds
uv run --locked streamlit run app.py
```

Open `/proxy/8502/` after your code-server address. The app listens on
`127.0.0.1:8502` only (`.streamlit/config.toml`); code-server's password protects
the proxy.

On your own machine, `setup_env.py` creates a random password for a Compose
server on `127.0.0.1:6382`; start it with `docker compose up -d --wait`, set
`TMDB_DATASET_DIR` to a copy of the dataset, then load and run as above and open
`http://localhost:8502`.

## Tests

```bash
uv run --locked --group test python -m pytest -q                 # no server needed
FLIX_LIVE=1 uv run --locked --group test python -m pytest -q     # also against the Compose server (database 15)
```

## Files

| File | What it does |
|---|---|
| `app.py` | the Streamlit pages: home, movie (`?movie=<id>`), search (`?q=<text>`) |
| `load_catalog.py` | reads `movies.parquet` and writes the `flix:` catalog in pipelines of 500 movies |
| `flix/keys.py` | every key the app reads or writes |
| `flix/recorder.py` | sends commands and remembers each with its latency, for the "Valkey commands" panels |
| `flix/catalog.py` | loads and reads the catalog; builds poster URLs only from TMDB paths |
| `flix/activity.py` | what Play, Rent and My list write |
| `flix/lessons.py` | reads the lessons' `ds:` keys |
| `flix/ui.py` | HTML and CSS for poster rows and the movie header; escapes every value |
