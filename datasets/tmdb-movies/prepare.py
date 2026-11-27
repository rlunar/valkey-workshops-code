"""Download a pinned version of the TMDB movies dataset and write build/dataset/movies.parquet.

Source: "The Ultimate 1Million Movies Dataset (TMDB + IMDb)" by alanvourch on Kaggle,
https://www.kaggle.com/datasets/alanvourch/tmdb-movies-daily-updates (Apache 2.0).
It is refreshed daily, so the version is pinned for reproducible workshops.

Every source row and column is kept. Only types change: ids and counts become
integers, scores become floats, release_date becomes a date. Text columns,
including the comma-separated lists (genres, cast, keywords, ...), are unchanged.

Usage: uv run --locked python prepare.py [--version 1074]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
import zipfile
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

DATASET = "alanvourch/tmdb-movies-daily-updates"
DEFAULT_VERSION = 1074
BUILD = Path(__file__).resolve().parent / "build"

# Read numbers as float64 first: the CSV writes counts as "2.0".
FLOATS = ["vote_average", "vote_count", "revenue", "runtime", "budget", "popularity", "imdb_rating", "imdb_votes"]
INTEGERS = {"id": pa.int64(), "vote_count": pa.int64(), "revenue": pa.int64(), "runtime": pa.int32(),
            "budget": pa.int64(), "imdb_votes": pa.int64()}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download(version: int) -> Path:
    target = BUILD / "source" / f"tmdb-movies-v{version}.zip"
    if target.exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://www.kaggle.com/api/v1/datasets/download/{DATASET}?datasetVersionNumber={version}"
    partial = target.with_suffix(".part")
    print(f"downloading {DATASET} version {version}")
    with urllib.request.urlopen(url, timeout=120) as response, partial.open("wb") as out:
        while block := response.read(1 << 20):
            out.write(block)
    partial.rename(target)
    return target


def read_movies(archive: Path) -> pa.Table:
    with zipfile.ZipFile(archive) as bundle:
        with bundle.open("TMDB_all_movies.csv") as raw:
            table = pacsv.read_csv(
                raw,
                read_options=pacsv.ReadOptions(block_size=64 << 20),
                parse_options=pacsv.ParseOptions(newlines_in_values=True),
                convert_options=pacsv.ConvertOptions(
                    column_types={"id": pa.int64(), **{c: pa.float64() for c in FLOATS}, "release_date": pa.string()},
                    strings_can_be_null=True,
                ),
            )
        state = json.loads(bundle.read("etl_state.json"))
    columns = {}
    for name in table.column_names:
        column = table[name]
        if name in INTEGERS and name != "id":
            column = pc.cast(pc.round(column), INTEGERS[name])
        elif name == "release_date":
            column = pc.cast(pc.strptime(column, format="%Y-%m-%d", unit="s", error_is_null=True), pa.date32())
        elif pa.types.is_string(column.type) or pa.types.is_large_string(column.type):
            # Empty strings and nulls mean the same in the source; keep nulls only.
            column = pc.if_else(pc.equal(column, ""), pa.scalar(None, pa.string()), column)
        columns[name] = column
    return pa.table(columns), state


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", type=int, default=DEFAULT_VERSION)
    args = parser.parse_args()

    archive = download(args.version)
    movies, state = read_movies(archive)
    out = BUILD / "dataset"
    out.mkdir(parents=True, exist_ok=True)
    pq.write_table(movies, out / "movies.parquet", compression="zstd", row_group_size=100_000)
    source = {
        "kaggle_dataset": DATASET,
        "kaggle_version": args.version,
        "archive_sha256": sha256(archive),
        "etl_state": state,
    }
    (out / "source.json").write_text(json.dumps(source, indent=2) + "\n")
    print(f"movies.parquet: {movies.num_rows:,} rows, {movies.num_columns} columns, "
          f"{(out / 'movies.parquet').stat().st_size / 1e6:.0f} MB")
    print(json.dumps(source, indent=2))


if __name__ == "__main__":
    main()
