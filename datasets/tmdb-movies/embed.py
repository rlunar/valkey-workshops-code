"""Embed every movie on CPU with MiniLM and write build/minilm-384/embeddings-NN.parquet.

The published dataset uses Qwen3-Embedding-0.6B vectors made on a GPU instead
(export_texts.py -> infra/embedding-jobs -> convert_embeddings.py). This script
stays for offline work and for comparing a small model with Qwen3.

Model: sentence-transformers/all-MiniLM-L6-v2 (Apache 2.0), 384 dimensions,
L2-normalized so cosine similarity equals the dot product.
Text: "<title>. <tagline>. <overview>" (tagline omitted when empty).

Work is done in resumable chunks under build/chunks/; rerunning skips finished
chunks. Shards hold at most --shard-rows rows so each file stays under Workshop
Studio's 1 GB S3 asset limit (500,000 rows x 384 float32 = 768 MB).

Usage: uv run --locked python embed.py [--limit N] [--benchmark 2000]
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DIM = 384
BUILD = Path(__file__).resolve().parent / "build"
CHUNK = 50_000


def texts(movies: pa.Table) -> tuple[np.ndarray, list[str]]:
    with_overview = movies.filter(pc.is_valid(movies["overview"]))
    ids = with_overview["id"].to_numpy()
    rows = zip(with_overview["title"].to_pylist(), with_overview["tagline"].to_pylist(),
               with_overview["overview"].to_pylist())
    return ids, [". ".join(part for part in (title, tagline, overview) if part) for title, tagline, overview in rows]


def vector_table(ids: np.ndarray, vectors: np.ndarray) -> pa.Table:
    flat = pa.array(vectors.astype(np.float32).ravel(), type=pa.float32())
    return pa.table({"id": pa.array(ids, pa.int64()), "embedding": pa.FixedSizeListArray.from_arrays(flat, DIM)})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, help="embed only the first N movies with an overview")
    parser.add_argument("--benchmark", type=int, help="time N movies and exit without writing")
    parser.add_argument("--batch-size", type=int, default=256)
    parser.add_argument("--shard-rows", type=int, default=500_000)
    args = parser.parse_args()

    from sentence_transformers import SentenceTransformer

    movies = pq.read_table(BUILD / "dataset" / "movies.parquet", columns=["id", "title", "tagline", "overview"])
    ids, inputs = texts(movies)
    if args.limit:
        ids, inputs = ids[: args.limit], inputs[: args.limit]
    model = SentenceTransformer(MODEL, device="cpu")

    if args.benchmark:
        started = time.monotonic()
        model.encode(inputs[: args.benchmark], batch_size=args.batch_size, normalize_embeddings=True)
        rate = args.benchmark / (time.monotonic() - started)
        print(f"{rate:,.0f} movies/s; {len(inputs):,} movies would take {len(inputs) / rate / 60:.1f} min")
        return

    chunks = BUILD / "chunks"
    chunks.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    for start in range(0, len(inputs), CHUNK):
        path = chunks / f"chunk-{start // CHUNK:04d}.parquet"
        if path.exists():
            continue
        vectors = model.encode(inputs[start:start + CHUNK], batch_size=args.batch_size,
                               normalize_embeddings=True, convert_to_numpy=True)
        pq.write_table(vector_table(ids[start:start + CHUNK], vectors), path.with_suffix(".part"), compression="zstd")
        path.with_suffix(".part").rename(path)
        done = min(start + CHUNK, len(inputs))
        elapsed = time.monotonic() - started
        print(f"{done:,}/{len(inputs):,} embedded, {elapsed / 60:.1f} min", flush=True)

    table = pa.concat_tables(pq.read_table(p) for p in sorted(chunks.glob("chunk-*.parquet")))
    out = BUILD / "minilm-384"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("embeddings-*.parquet"):
        old.unlink()
    for shard, start in enumerate(range(0, table.num_rows, args.shard_rows)):
        path = out / f"embeddings-{shard:02d}.parquet"
        pq.write_table(table.slice(start, args.shard_rows), path, compression="zstd", row_group_size=50_000)
        print(f"{path.name}: {min(args.shard_rows, table.num_rows - start):,} rows, {path.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
