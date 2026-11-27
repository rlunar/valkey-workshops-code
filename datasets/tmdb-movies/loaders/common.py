"""Read the dataset files for every loader.

Movies are streamed in record batches; embeddings are held in one float32 array
(1,082,126 x 1024 = 4.4 GB; the files store float16) with an id -> row map, so
each movie finds its vector without a join. --limit keeps the most-voted movies
for smaller instances.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

DATASET = Path(__file__).resolve().parents[1] / "build" / "dataset"

# Source list columns and their separators; loaders add normalized tag fields.
LIST_SEPARATORS = {
    "genres": ", ", "cast": ", ", "director": ", ", "writers": ", ", "producers": ", ",
    "production_companies": ", ", "production_countries": ", ", "spoken_languages": ", ",
    "keywords": "|",
}


def manifest() -> dict:
    return json.loads((DATASET / "manifest.json").read_text())


def dimensions() -> int:
    return int(manifest()["embedding"]["dimensions"])


def selected_ids(limit: int | None) -> set[int] | None:
    """The ids of the `limit` most-voted movies, or None for all of them."""
    if not limit:
        return None
    table = pq.read_table(DATASET / "movies.parquet", columns=["id", "vote_count"])
    order = pc.sort_indices(table, sort_keys=[("vote_count", "descending"), ("id", "ascending")])
    return set(pc.take(table["id"], order[:limit]).to_pylist())


def embeddings(ids: set[int] | None = None) -> tuple[np.ndarray, dict[int, int]]:
    """float32 vectors (databases index float32) and an id -> row map; only `ids` if given."""
    dim = dimensions()
    parts = sorted(DATASET.glob("embeddings-*.parquet"))
    keep = pa.array(sorted(ids), pa.int64()) if ids is not None else None
    all_ids, vectors = [], []
    for part in parts:
        table = pq.read_table(part)
        if keep is not None:
            table = table.filter(pc.is_in(table["id"], value_set=keep))
        all_ids.append(table["id"].to_numpy())
        flat = table["embedding"].combine_chunks().flatten().to_numpy(zero_copy_only=False)
        vectors.append(flat.reshape(-1, dim).astype(np.float32))
    all_ids = np.concatenate(all_ids)
    return np.concatenate(vectors), {int(i): n for n, i in enumerate(all_ids)}


def movie_batches(batch_size: int = 5_000, ids: set[int] | None = None) -> Iterator[list[dict]]:
    """Movies as dicts with Python values; None for missing values."""
    source = pq.ParquetFile(DATASET / "movies.parquet")
    for batch in source.iter_batches(batch_size=batch_size):
        if ids is not None:
            batch = batch.filter(pc.is_in(batch["id"], value_set=pa.array(sorted(ids), pa.int64())))
        if batch.num_rows:
            yield batch.to_pylist()


def split(value: str | None, column: str) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(LIST_SEPARATORS[column]) if part.strip()]


def watch_batches(batch_size: int = 50_000, ids: set[int] | None = None) -> Iterator[list[dict]]:
    source = pq.ParquetFile(DATASET / "watch_history.parquet")
    for batch in source.iter_batches(batch_size=batch_size):
        if ids is not None:
            batch = batch.filter(pc.is_in(batch["tmdb_id"], value_set=pa.array(sorted(ids), pa.int64())))
        if batch.num_rows:
            yield batch.to_pylist()
