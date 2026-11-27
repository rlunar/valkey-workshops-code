"""Make the published float16 embeddings from the full-precision GPU job output.

Reads build/embeddings-float32/ (the files and manifest.json written by
infra/embedding-jobs), checks every file against that manifest, and writes
build/dataset/embeddings-NN.parquet with the same ids, order and dimensions,
cast to float16. Each file stays under --shard-max-bytes so it fits Workshop
Studio's 1 GB per-file asset limit. build/dataset/embedding.json records the
model, revision and conversion for manifest.py and the loaders.

float16 keeps about three significant digits; on these L2-normalized vectors
the cosine to the float32 original is at least 0.9997 (manifest: min_cosine_to_float32).

--top N keeps only the embeddings of the N most-voted movies (vote_count
descending, then id ascending: the same rule as the workshop loader's --limit).
The published Workshop Studio dataset uses --top 250000 to fit the asset quota.

Usage: uv run --locked python convert_embeddings.py [--top N] [--dims N]
"""

from __future__ import annotations

import argparse
import json

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from embed import BUILD
from manifest import sha256

SOURCE = BUILD / "embeddings-float32"
DATASET = BUILD / "dataset"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dims", type=int, help="keep the first N dimensions and re-normalize (Matryoshka)")
    parser.add_argument("--shard-max-bytes", type=int, default=900 * 1024 * 1024)
    parser.add_argument("--top", type=int, help="keep only the embeddings of the N most-voted movies")
    args = parser.parse_args()

    keep = None
    if args.top:
        movies = pq.read_table(DATASET / "movies.parquet", columns=["id", "vote_count"])
        order = pc.sort_indices(movies, sort_keys=[("vote_count", "descending"), ("id", "ascending")])
        keep = pc.take(movies["id"], order[: args.top])

    job = json.loads((SOURCE / "manifest.json").read_text())
    for shard in job["shards"]:
        if sha256(SOURCE / shard["file"]) != shard["sha256"]:
            raise SystemExit(f"{shard['file']} does not match {SOURCE / 'manifest.json'}")
    dims = args.dims or job["dims"]
    if dims > job["dims"]:
        raise SystemExit(f"--dims {dims} is larger than the source's {job['dims']}")

    for old in DATASET.glob("embeddings-*.parquet"):
        old.unlink()
    shard_rows = args.shard_max_bytes // (8 + 2 * dims)
    pending: list[pa.Table] = []
    pending_rows = written = 0
    cosine_min = 1.0

    def flush(table: pa.Table) -> None:
        nonlocal written
        path = DATASET / f"embeddings-{written:02d}.parquet"
        pq.write_table(table, path, compression="zstd", row_group_size=50_000)
        print(f"{path.name}: {table.num_rows:,} rows, {path.stat().st_size / 1e6:,.0f} MB", flush=True)
        written += 1

    for shard in job["shards"]:
        table = pq.read_table(SOURCE / shard["file"])
        if keep is not None:
            table = table.filter(pc.is_in(table["id"], value_set=keep))
        full = table["embedding"].combine_chunks().flatten().to_numpy(zero_copy_only=False).reshape(-1, job["dims"])
        vectors = full[:, :dims].astype(np.float32)
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        half = vectors.astype(np.float16)
        cosine_min = min(cosine_min, float((half.astype(np.float32) * vectors).sum(axis=1).min()))
        flat = pa.array(half.ravel(), type=pa.float16())
        pending.append(pa.table({"id": table["id"], "embedding": pa.FixedSizeListArray.from_arrays(flat, dims)}))
        pending_rows += table.num_rows
        while pending_rows >= shard_rows:
            merged = pa.concat_tables(pending)
            flush(merged.slice(0, shard_rows))
            pending, pending_rows = [merged.slice(shard_rows)], merged.num_rows - shard_rows
    if pending_rows:
        flush(pa.concat_tables(pending))

    info = {
        "model": job["model_id"],
        "revision": job["model_revision"],
        "dimensions": dims,
        "dtype": "float16",
        "normalized": True,
        "text": "<title>. <tagline>. <overview>",
        "rows": sum(pq.read_metadata(p).num_rows for p in DATASET.glob("embeddings-*.parquet")),
        "subset": ({"rule": "the N most-voted movies (vote_count descending, id ascending) that have an embedding",
                    "top_movies": args.top} if args.top else None),
        "source": {
            "dtype": job["dtype"], "dimensions": job["dims"], "torch_dtype": job["torch_dtype"],
            "max_seq_length": job["max_seq_length"], "training_job": job["training_job"],
            "instance_type": job["instance_type"], "versions": job["versions"],
            "rows": job["rows"],
            "shards": job["shards"],
        },
        "min_cosine_to_float32": round(cosine_min, 6),
    }
    (DATASET / "embedding.json").write_text(json.dumps(info, indent=2) + "\n")
    print(f"min cosine float16 vs float32: {cosine_min:.6f}")


if __name__ == "__main__":
    main()
