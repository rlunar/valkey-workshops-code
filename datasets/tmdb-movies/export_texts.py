"""Write build/embed-input/texts.parquet: the `id, text` table that embedding jobs consume.

Same rows and text as embed.py: every movie with an overview, embedded as
"<title>. <tagline>. <overview>" (tagline omitted when empty). Use it as the
--input of infra/embedding-jobs/run.sh to embed the catalog on a GPU.

Usage: uv run --locked python export_texts.py [--limit N]
"""

from __future__ import annotations

import argparse

import pyarrow as pa
import pyarrow.parquet as pq

from embed import BUILD, texts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, help="export only the first N movies with an overview")
    args = parser.parse_args()

    movies = pq.read_table(BUILD / "dataset" / "movies.parquet", columns=["id", "title", "tagline", "overview"])
    ids, inputs = texts(movies)
    if args.limit:
        ids, inputs = ids[: args.limit], inputs[: args.limit]
    out = BUILD / "embed-input" / ("texts.parquet" if not args.limit else f"texts-{args.limit}.parquet")
    out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"id": pa.array(ids, pa.int64()), "text": pa.array(inputs, pa.string())}), out,
                   compression="zstd")
    print(f"{out}: {len(inputs):,} rows, {out.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
