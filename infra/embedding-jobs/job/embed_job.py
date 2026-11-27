"""Embed an `id, text` Parquet table on a GPU inside a SageMaker Training job.

The container is an AWS Deep Learning Container for PyTorch. This script installs
its pinned Python dependencies, loads a sentence-transformers model at a pinned
Hugging Face revision, and writes:

  <OUTPUT_S3_URI>/embeddings-NN.parquet   id (int64) + embedding (fixed-size list)
  <OUTPUT_S3_URI>/manifest.json           model, revision, dims, dtype, rows, hashes

Work is split into chunks saved under /opt/ml/checkpoints. SageMaker copies that
directory to S3 and restores it after a Spot interruption, so a restarted job
skips the chunks it already finished.

Configuration comes from environment variables set by the state machine; see
README.md for the full list.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

REQUIREMENTS = [
    "sentence-transformers==5.7.0",
    "transformers==5.24.1",
    "pyarrow==26.0.1",
]

# EMBED_JOB_LOCAL=1 runs the same code on a workstation for a smoke test: no pip
# install, CPU allowed, paths under EMBED_JOB_ROOT, and OUTPUT_S3_URI may be file://.
LOCAL = os.environ.get("EMBED_JOB_LOCAL") == "1"
ROOT = Path(os.environ.get("EMBED_JOB_ROOT", "/opt/ml")) if LOCAL else Path("/opt/ml")
INPUT_DIR = ROOT / "input" / "data" / "texts"
CHECKPOINTS = ROOT / "checkpoints"
SCRATCH = ROOT / "output" / "data"


def log(message: str) -> None:
    print(f"[embed-job] {message}", flush=True)


def install_requirements() -> None:
    # Keep the container's CUDA build of torch: pin it in a constraints file so pip
    # cannot replace it with a different wheel while resolving the other packages.
    torch_version = subprocess.run(
        [sys.executable, "-c", "import torch; print(torch.__version__)"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    constraints = Path("/tmp/constraints.txt")
    constraints.write_text(f"torch=={torch_version}\n")
    log(f"installing {', '.join(REQUIREMENTS)} (torch pinned at {torch_version})")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", "--no-cache-dir",
         "--disable-pip-version-check", "-c", str(constraints), *REQUIREMENTS],
        check=True,
    )


class Config:
    def __init__(self, env: dict[str, str]) -> None:
        self.model_id = env["MODEL_ID"]
        self.model_revision = env["MODEL_REVISION"]
        self.output_s3_uri = env["OUTPUT_S3_URI"].rstrip("/")
        self.dims = int(env.get("DIMS", "0"))
        self.dtype = env.get("OUTPUT_DTYPE", "float32")
        self.torch_dtype = env.get("TORCH_DTYPE", "bfloat16")
        self.batch_size = int(env.get("BATCH_SIZE", "128"))
        self.max_seq_length = int(env.get("MAX_SEQ_LENGTH", "512"))
        self.chunk_rows = int(env.get("CHUNK_ROWS", "50000"))
        self.shard_max_bytes = int(env.get("SHARD_MAX_BYTES", str(900 * 1024 * 1024)))
        self.prompt_name = env.get("PROMPT_NAME", "")
        if self.dtype not in ("float32", "float16"):
            raise ValueError(f"OUTPUT_DTYPE must be float32 or float16, not {self.dtype!r}")
        if not self.output_s3_uri.startswith("s3://") and not (LOCAL and self.output_s3_uri.startswith("file://")):
            raise ValueError("OUTPUT_S3_URI must be an s3:// URI")

    def fingerprint(self) -> dict[str, object]:
        """Settings that change the vectors. A checkpoint made with other settings is not reused."""
        return {
            "model_id": self.model_id, "model_revision": self.model_revision, "dims": self.dims,
            "dtype": self.dtype, "torch_dtype": self.torch_dtype, "max_seq_length": self.max_seq_length,
            "chunk_rows": self.chunk_rows, "prompt_name": self.prompt_name,
        }


def read_inputs():
    import pyarrow as pa
    import pyarrow.parquet as pq

    files = sorted(INPUT_DIR.rglob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"no .parquet files under {INPUT_DIR}")
    table = pa.concat_tables(pq.read_table(f, columns=["id", "text"]) for f in files)
    if table["id"].null_count or table["text"].null_count:
        raise ValueError("input has null id or text values")
    log(f"read {table.num_rows:,} rows from {len(files)} file(s)")
    return table["id"].to_numpy().astype("int64"), table["text"].to_pylist()


def checkpoint_matches(config: Config, rows: int) -> bool:
    marker = CHECKPOINTS / "config.json"
    expected = {**config.fingerprint(), "rows": rows}
    if marker.exists() and json.loads(marker.read_text()) == expected:
        return True
    for stale in CHECKPOINTS.glob("chunk-*.parquet"):
        stale.unlink()
    marker.write_text(json.dumps(expected, indent=2, sort_keys=True))
    return False


def vector_table(ids, vectors, dims: int, dtype: str):
    import numpy as np
    import pyarrow as pa

    arrow_type = pa.float16() if dtype == "float16" else pa.float32()
    flat = pa.array(vectors.astype(np.float16 if dtype == "float16" else np.float32).ravel(), type=arrow_type)
    return pa.table({"id": pa.array(ids, pa.int64()), "embedding": pa.FixedSizeListArray.from_arrays(flat, dims)})


def encode_chunks(config: Config, ids, texts) -> int:
    import numpy as np
    import pyarrow.parquet as pq
    import torch
    from sentence_transformers import SentenceTransformer

    log(f"GPU: {gpu_name()}")
    if not torch.cuda.is_available() and not LOCAL:
        raise RuntimeError("CUDA is not available; this job expects a GPU instance")
    model = SentenceTransformer(
        config.model_id,
        revision=config.model_revision,
        device="cuda" if torch.cuda.is_available() else "cpu",
        model_kwargs={"torch_dtype": getattr(torch, config.torch_dtype), "attn_implementation": "sdpa"},
        processor_kwargs={"padding_side": "left"},
    )
    model.max_seq_length = config.max_seq_length
    native_dims = model.get_embedding_dimension()
    dims = config.dims or native_dims
    if dims > native_dims:
        raise ValueError(f"DIMS={dims} is larger than the model's {native_dims} dimensions")
    log(f"model {config.model_id}@{config.model_revision}: {native_dims} dims, writing {dims} as {config.dtype}")

    resumed = checkpoint_matches(config, len(texts))
    started = time.monotonic()
    encoded = 0
    for start in range(0, len(texts), config.chunk_rows):
        path = CHECKPOINTS / f"chunk-{start // config.chunk_rows:05d}.parquet"
        end = min(start + config.chunk_rows, len(texts))
        if resumed and path.exists() and pq.read_metadata(path).num_rows == end - start:
            continue
        kwargs = {"prompt_name": config.prompt_name} if config.prompt_name else {}
        vectors = model.encode(texts[start:end], batch_size=config.batch_size, convert_to_numpy=True,
                               normalize_embeddings=False, **kwargs).astype(np.float32)
        # Matryoshka truncation, then L2-normalize so cosine similarity equals the dot product.
        vectors = vectors[:, :dims]
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        tmp = path.with_name(f".{path.name}.tmp")
        pq.write_table(vector_table(ids[start:end], vectors, dims, config.dtype), tmp, compression="zstd")
        os.replace(tmp, path)
        encoded += end - start
        rate = encoded / (time.monotonic() - started)
        log(f"{end:,}/{len(texts):,} rows, {rate:,.0f} rows/s, ~{(len(texts) - end) / rate / 60:.1f} min left")
    return dims


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_shards(config: Config, dims: int) -> list[dict[str, object]]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    table = pa.concat_tables(pq.read_table(p) for p in sorted(CHECKPOINTS.glob("chunk-*.parquet")))
    bytes_per_row = 8 + dims * (2 if config.dtype == "float16" else 4)
    shard_rows = max(1, config.shard_max_bytes // bytes_per_row)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    shards = []
    for number, start in enumerate(range(0, table.num_rows, shard_rows)):
        path = SCRATCH / f"embeddings-{number:02d}.parquet"
        part = table.slice(start, shard_rows)
        pq.write_table(part, path, compression="zstd", row_group_size=50_000)
        shards.append({"file": path.name, "rows": part.num_rows, "bytes": path.stat().st_size, "sha256": sha256(path)})
        log(f"{path.name}: {part.num_rows:,} rows, {path.stat().st_size / 1e6:,.0f} MB")
    return shards


def upload(config: Config, shards: list[dict[str, object]], manifest: dict[str, object]) -> None:
    if config.output_s3_uri.startswith("file://"):
        import shutil

        target = Path(config.output_s3_uri.removeprefix("file://"))
        target.mkdir(parents=True, exist_ok=True)
        for shard in shards:
            shutil.copy2(SCRATCH / shard["file"], target / shard["file"])
        (target / "manifest.json").write_text(json.dumps(manifest, indent=2))
        log(f"copied {len(shards)} shard(s) and manifest.json to {target}/")
        return
    import boto3

    bucket, _, prefix = config.output_s3_uri.removeprefix("s3://").partition("/")
    s3 = boto3.client("s3")
    for shard in shards:
        s3.upload_file(str(SCRATCH / shard["file"]), bucket, f"{prefix}/{shard['file']}")
    s3.put_object(Bucket=bucket, Key=f"{prefix}/manifest.json", ContentType="application/json",
                  Body=json.dumps(manifest, indent=2).encode())
    log(f"uploaded {len(shards)} shard(s) and manifest.json to {config.output_s3_uri}/")


def gpu_name() -> str:
    import torch

    return torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none"


def instance_type() -> str:
    resource_config = Path("/opt/ml/input/config/resourceconfig.json")
    if resource_config.exists():
        return json.loads(resource_config.read_text()).get("current_instance_type", "")
    return ""


def main() -> None:
    if not LOCAL:
        install_requirements()
    import pyarrow
    import sentence_transformers
    import torch
    import transformers

    config = Config(dict(os.environ))
    CHECKPOINTS.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    ids, texts = read_inputs()
    dims = encode_chunks(config, ids, texts)
    shards = write_shards(config, dims)
    manifest = {
        **config.fingerprint(),
        "dims": dims,
        "rows": sum(int(s["rows"]) for s in shards),
        "normalized": True,
        "shards": shards,
        "training_job": os.environ.get("JOB_NAME", ""),
        "instance_type": instance_type(),
        "gpu": gpu_name(),
        "seconds": round(time.monotonic() - started),
        "versions": {
            "python": platform.python_version(), "torch": torch.__version__,
            "transformers": transformers.__version__, "sentence_transformers": sentence_transformers.__version__,
            "pyarrow": pyarrow.__version__,
        },
    }
    upload(config, shards, manifest)


if __name__ == "__main__":
    main()
