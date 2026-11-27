#!/usr/bin/env bash
# Start an embedding job on the deployed EmbeddingJobs stack.
#
#   ./run.sh --input FILE_OR_DIR --run NAME [--set key=value ...] [--wait] [--download DIR]
#
# --input     Parquet file, or a directory of Parquet files, with columns id (int64) and text (string)
# --run       run name: letters, digits and hyphens, at most 40 characters. Inputs go to
#             s3://<bucket>/inputs/NAME/ and results to s3://<bucket>/outputs/NAME/
# --set       override a job default, e.g. --set dims=768 --set outputDtype=float16 --set useSpot=false
#             (keys are listed in README.md; numbers and true/false are sent as JSON values)
# --wait      poll until the execution finishes, then print its output
# --download  after a successful --wait, copy outputs/NAME/ to DIR
#
# Uses the normal AWS CLI credential chain; --wait needs credentials that outlast the job.
# If they expire, the job keeps running; check it with `aws sagemaker describe-training-job`.
# STACK (default EmbeddingJobs) and AWS_REGION (default us-east-1) select the stack.
set -euo pipefail

STACK="${STACK:-EmbeddingJobs}"
export AWS_REGION="${AWS_REGION:-us-east-1}"
export AWS_SDK_UA_APP_ID="${AWS_SDK_UA_APP_ID:-AWSSkill-SageMaker}"

usage() { sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
die() { echo "run.sh: $*" >&2; exit 1; }

input="" run="" wait=false download="" sets=()
while (($#)); do
  case "$1" in
    --input) input="${2:?}"; shift 2 ;;
    --run) run="${2:?}"; shift 2 ;;
    --set) sets+=("${2:?}"); shift 2 ;;
    --wait) wait=true; shift ;;
    --download) download="${2:?}"; wait=true; shift 2 ;;
    -h|--help) usage ;;
    *) echo "unknown argument: $1" >&2; usage 2 ;;
  esac
done
[[ -n "$input" && -n "$run" ]] || usage 2
[[ "$run" =~ ^[a-zA-Z0-9](-?[a-zA-Z0-9])*$ && ${#run} -le 40 ]] || die "--run must be letters, digits and single hyphens, at most 40 characters"
[[ -e "$input" ]] || die "no such file or directory: $input"

output() {
  aws cloudformation describe-stacks --stack-name "$STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}
bucket="$(output BucketName)"
machine="$(output StateMachineArn)"
[[ -n "$bucket" && "$bucket" != None && -n "$machine" ]] || die "stack $STACK has no BucketName/StateMachineArn outputs; deploy it first"

echo "Uploading $input to s3://$bucket/inputs/$run/"
if [[ -d "$input" ]]; then
  aws s3 sync "$input" "s3://$bucket/inputs/$run/" --exclude '*' --include '*.parquet' --delete --only-show-errors
else
  aws s3 cp "$input" "s3://$bucket/inputs/$run/$(basename "$input")" --only-show-errors
fi

# Build the execution input with Python so values are JSON-encoded, never spliced into a string.
payload="$(python3 - "$run" "${sets[@]}" <<'PY'
import json, sys
run, *pairs = sys.argv[1:]
body = {"inputPrefix": f"inputs/{run}/", "outputPrefix": f"outputs/{run}"}
for pair in pairs:
    key, sep, value = pair.partition("=")
    if not sep or not key:
        sys.exit(f"--set expects key=value, got {pair!r}")
    try:
        body[key] = json.loads(value)
    except json.JSONDecodeError:
        body[key] = value
print(json.dumps(body))
PY
)"

name="$run-$(date -u +%Y%m%d%H%M%S)"
echo "Starting execution $name with $payload"
execution="$(aws stepfunctions start-execution --state-machine-arn "$machine" --name "$name" \
  --input "$payload" --query executionArn --output text)"
echo "Execution: $execution"
echo "Training job logs: CloudWatch log group /aws/sagemaker/TrainingJobs, stream prefix $name/"

$wait || exit 0
while :; do
  status="$(aws stepfunctions describe-execution --execution-arn "$execution" --query status --output text)"
  [[ "$status" == RUNNING ]] || break
  job="$(aws sagemaker describe-training-job --training-job-name "$name" \
    --query '[TrainingJobStatus,SecondaryStatus]' --output text 2>/dev/null || echo 'not created yet')"
  echo "$(date -u +%H:%M:%S) execution RUNNING, training job: $job"
  sleep 60
done
aws stepfunctions describe-execution --execution-arn "$execution" --query '{status:status,output:output,error:error,cause:cause}'
[[ "$status" == SUCCEEDED ]] || exit 1
aws sagemaker describe-training-job --training-job-name "$name" \
  --query '{trainingSeconds:TrainingTimeInSeconds,billableSeconds:BillableTimeInSeconds,instance:ResourceConfig.InstanceType,spot:EnableManagedSpotTraining}'

if [[ -n "$download" ]]; then
  mkdir -p "$download"
  aws s3 sync "s3://$bucket/outputs/$run/" "$download" --only-show-errors
  echo "Downloaded to $download"
fi
