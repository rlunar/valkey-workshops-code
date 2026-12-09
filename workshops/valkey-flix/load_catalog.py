"""Load the Valkey Flix catalog from the TMDB movies dataset.

    uv run --locked python load_catalog.py            # the 5,000 most-voted movies
    uv run --locked python load_catalog.py --limit 500

Reads movies.parquet from TMDB_DATASET_DIR (on the workshop instance the
bootstrap downloads it to ~/workshop/datasets/tmdb-movies/build/dataset) and
writes the flix: keys listed in flix/catalog.py, in pipelines of 500 movies.
Rerunning replaces the catalog. It never touches the lessons' ds: keys.
"""

from __future__ import annotations

import argparse
import time

from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TimeElapsedColumn

from flix import catalog
from valkey_client_manager import ValkeyClientManager

console = Console(emoji=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=5000, help="number of most-voted movies (default 5000)")
    args = parser.parse_args()
    if not (catalog.dataset_dir() / "movies.parquet").exists():
        raise SystemExit(f"No movies.parquet in {catalog.dataset_dir()}; set TMDB_DATASET_DIR (see README.md).")

    started = time.perf_counter()
    with ValkeyClientManager(default_port=16379) as manager, Progress(
        "[progress.description]{task.description}", BarColumn(), MofNCompleteColumn(), TimeElapsedColumn(), console=console,
    ) as bar:
        task = bar.add_task("movies", total=args.limit)
        loaded = catalog.load(manager.client, limit=args.limit, progress=lambda done, total: bar.update(task, completed=done, total=total))
        used = manager.client.custom_command(["MEMORY", "USAGE", "flix:popular"])
    console.print(f"Loaded {loaded:,} movies in {time.perf_counter() - started:.1f} s "
                  f"(flix:popular alone uses {int(used):,} bytes). Next: uv run --locked streamlit run app.py")


if __name__ == "__main__":
    main()
