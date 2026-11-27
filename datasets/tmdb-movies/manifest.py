"""Write build/dataset/manifest.json: every file's size, SHA-256 and row count.

Loaders and the workshop bootstrap verify downloads against it.

Usage: uv run --locked python manifest.py
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pyarrow.parquet as pq

DATASET = Path(__file__).resolve().parent / "build" / "dataset"
ASSET_LIMIT = 1_000_000_000  # Workshop Studio S3 assets: 1 GB per file


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> None:
    files = {}
    for path in sorted(DATASET.glob("*.parquet")):
        meta = pq.read_metadata(path)
        files[path.name] = {
            "bytes": path.stat().st_size,
            "sha256": sha256(path),
            "rows": meta.num_rows,
            "columns": [meta.schema.column(i).path for i in range(meta.num_columns)],
        }
        if path.stat().st_size >= ASSET_LIMIT:
            raise SystemExit(f"{path.name} is over the 1 GB asset limit")
    embeddings = sum(f["rows"] for name, f in files.items() if name.startswith("embeddings-"))
    manifest = {
        "name": "tmdb-movies",
        "version": "2.0.0",
        "source": json.loads((DATASET / "source.json").read_text()),
        # Written by convert_embeddings.py: model, revision, dims, dtype and the GPU job it came from.
        "embedding": {**json.loads((DATASET / "embedding.json").read_text()), "rows": embeddings},
        "watch_history": {"generator": "synth_watch.py", "seed": 7, "users": files["users.parquet"]["rows"]},
        "files": files,
        "total_bytes": sum(f["bytes"] for f in files.values()),
    }
    (DATASET / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for name, f in files.items():
        print(f"{name:28} {f['rows']:>10,} rows {f['bytes'] / 1e6:>8.0f} MB")
    print(f"total {manifest['total_bytes'] / 1e6:,.0f} MB")


if __name__ == "__main__":
    main()
