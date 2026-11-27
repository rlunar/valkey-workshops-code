# Embedding jobs

A small CDK app for one-off GPU embedding runs. You upload a Parquet table with
`id` and `text` columns, and a Step Functions state machine runs one SageMaker
Training job that embeds every row with a
[sentence-transformers](https://www.sbert.net/) model and writes Parquet shards
back to S3. Nothing keeps running between jobs, so you pay only for the GPU time
of each run (plus S3 storage).

It was built to embed the [TMDB movies dataset](../../datasets/tmdb-movies/) with
[Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B), and it
works for any `id, text` table and any sentence-transformers model.

## Why a Training job

SageMaker Processing would be the natural fit for batch inference, but new
accounts often have a quota of 0 for GPU Processing instances, while Training
quotas are usually 1 or more. A Training job also gives:

- **Managed Spot Training**, typically much cheaper than on-demand.
- **Checkpoints**: the job saves finished chunks to `/opt/ml/checkpoints`, which
  SageMaker copies to S3. After a Spot interruption the job restarts and skips
  those chunks.

Check your quotas for the instance type in the
[Service Quotas console](https://console.aws.amazon.com/servicequotas/home/services/sagemaker/quotas):
"*ml.g6.xlarge for training job usage*" and
"*ml.g6.xlarge for spot training job usage*".

## What gets deployed

| Resource | Purpose |
|---|---|
| S3 bucket | `inputs/<run>/`, `outputs/<run>/`, `checkpoints/<job>/` and `model-artifacts/` (empty `model.tar.gz` every Training job creates). Private, SSE-S3, TLS only, retained on stack deletion. Checkpoints and model artifacts expire after 30 days. |
| SageMaker execution role | Reads `inputs/` and the job script, writes `outputs/`, `checkpoints/` and `model-artifacts/`, pulls the PyTorch Deep Learning Container, and writes `/aws/sagemaker/TrainingJobs` logs. Trust is limited to training jobs in this account. |
| Step Functions state machine | Merges the execution input with the defaults below and runs `sagemaker:createTrainingJob.sync`, on Spot or on-demand. Logs to CloudWatch (30 days) with X-Ray tracing. |
| Job script asset | [`job/embed_job.py`](job/embed_job.py), uploaded to the CDK bootstrap bucket. |

The container is the AWS Deep Learning Container
`pytorch-training:2.10.0-gpu-py313-cu130-ubuntu22.04-sagemaker`, pinned by
digest in [`lib/embedding-jobs-stack.ts`](lib/embedding-jobs-stack.ts). At start
the script installs pinned `sentence-transformers`, `transformers` and `pyarrow`
without changing the container's CUDA build of PyTorch. The model is downloaded
from Hugging Face at a pinned commit.

The app runs the [cdk-nag](https://github.com/cdklabs/cdk-nag) AwsSolutions
checks on every synth. The remaining acknowledgments are explained in the stack
code.

## Prerequisites

- Node.js 22 or later (`mise install` reads [`mise.toml`](mise.toml))
- AWS CLI v2 and credentials for the target account
- A [bootstrapped](https://docs.aws.amazon.com/cdk/v2/guide/bootstrapping.html) account and region
- Python 3 (used by `run.sh` to build the execution input)

## Deploy

```bash
npm ci
npm test                         # unit tests and cdk-nag
npx cdk synth --strict
npx cdk diff
npx cdk deploy                   # stack name EmbeddingJobs; -c stackName=... for another copy
```

The stack defaults to `us-east-1`. Set `CDK_DEFAULT_REGION` to deploy elsewhere;
the Deep Learning Container image must then be in that region's registry, so pass
your region's image URI through `EmbeddingJobsStackProps.image`.

## Run a job

```bash
# 1. Make the id/text table (TMDB example)
cd ../../datasets/tmdb-movies && uv run --locked python export_texts.py && cd -

# 2. Embed it, wait, and download the shards
./run.sh --input ../../datasets/tmdb-movies/build/embed-input/texts.parquet \
  --run tmdb-v1074-qwen3-1024 --wait --download ../../datasets/tmdb-movies/build/qwen3-1024
```

Each execution is named `<run>-<UTC timestamp>`; the Training job gets the same
name. Results land in `s3://<bucket>/outputs/<run>/`:

| File | Contents |
|---|---|
| `embeddings-NN.parquet` | `id` (int64) and `embedding` (fixed-size list of float32 or float16), L2-normalized, in input order. Each file stays under `shardMaxBytes`. |
| `manifest.json` | model, revision, dims, dtype, row count, SHA-256 and size of every shard, run time, library versions |

Try a small table first, for example `export_texts.py --limit 2000`, to check the
setup for a few cents before the full run.

### Settings

Override any default with `--set key=value` (or the same keys in the execution
input if you call `aws stepfunctions start-execution` yourself).

| Key | Default | Meaning |
|---|---|---|
| `modelId` | `Qwen/Qwen3-Embedding-0.6B` | Hugging Face model id |
| `modelRevision` | `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3` | commit hash; pin one for reproducible runs |
| `dims` | `0` (native, 1024 for Qwen3-0.6B) | keep the first N dimensions and re-normalize (Matryoshka models only) |
| `outputDtype` | `float32` | `float32` or `float16` |
| `torchDtype` | `bfloat16` | model precision on the GPU |
| `batchSize` | `128` | encode batch size |
| `maxSeqLength` | `512` | tokens per text; longer texts are truncated |
| `chunkRows` | `50000` | rows per checkpoint chunk |
| `shardMaxBytes` | `943718400` (900 MiB) | upper bound per output file |
| `promptName` | empty | sentence-transformers prompt, e.g. `query` for Qwen3 queries; leave empty for documents |
| `instanceType` | `ml.g6.xlarge` | one NVIDIA L4, 24 GB |
| `volumeSizeGb` | `50` | EBS volume for the container |
| `useSpot` | `true` | Managed Spot Training; `false` for on-demand |
| `maxRuntimeSeconds` | `14400` | job stops after 4 hours of running |
| `maxWaitSeconds` | `28800` | Spot only: runtime plus time waiting for capacity |

Change the defaults for every run in `DEFAULTS` in the stack, or per stack with
`EmbeddingJobsStackProps.defaults`.

## Test the job script locally

`EMBED_JOB_LOCAL=1` runs the same script on a workstation: it skips the pip
install, allows CPU, reads from `EMBED_JOB_ROOT`, and writes to a `file://`
output. With the TMDB dataset environment:

```bash
R=/tmp/embed-smoke; mkdir -p $R/input/data/texts
cp ../../datasets/tmdb-movies/build/embed-input/texts-2000.parquet $R/input/data/texts/
cd ../../datasets/tmdb-movies
EMBED_JOB_LOCAL=1 EMBED_JOB_ROOT=$R OUTPUT_S3_URI=file://$R/out \
  MODEL_ID=Qwen/Qwen3-Embedding-0.6B MODEL_REVISION=97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3 \
  TORCH_DTYPE=float32 BATCH_SIZE=32 \
  uv run --locked python ../../infra/embedding-jobs/job/embed_job.py
```

Rerunning with the same settings reuses the chunks in `$R/checkpoints`.

## Costs and cleanup

You pay for the Training job's billable seconds, S3 storage, and a few Step
Functions transitions. See [SageMaker AI pricing](https://aws.amazon.com/sagemaker/ai/pricing/)
for the instance price; `BillableTimeInSeconds` in the execution output shows
what a run used.

`npx cdk destroy` removes the roles and state machine. The bucket is retained so
results are not lost; empty and delete it yourself when you no longer need it.
