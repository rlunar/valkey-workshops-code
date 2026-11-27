import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import { CfnOutput, Duration, RemovalPolicy, Stack, type StackProps, Validations } from 'aws-cdk-lib';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Asset } from 'aws-cdk-lib/aws-s3-assets';
import * as sfn from 'aws-cdk-lib/aws-stepfunctions';
import type { Construct } from 'constructs';

const here = path.dirname(fileURLToPath(import.meta.url));

/** Settings a run can override in its execution input. Keys match the input JSON. */
export interface JobDefaults {
  readonly modelId: string;
  /** Hugging Face commit hash; a branch name would make runs unreproducible. */
  readonly modelRevision: string;
  /** Matryoshka truncation; 0 keeps the model's native size. */
  readonly dims: number;
  readonly outputDtype: 'float32' | 'float16';
  readonly torchDtype: 'bfloat16' | 'float16' | 'float32';
  readonly batchSize: number;
  readonly maxSeqLength: number;
  readonly chunkRows: number;
  readonly shardMaxBytes: number;
  /** sentence-transformers prompt name, e.g. "query" for Qwen3 query embeddings. Empty for documents. */
  readonly promptName: string;
  readonly instanceType: string;
  readonly volumeSizeGb: number;
  readonly useSpot: boolean;
  readonly maxRuntimeSeconds: number;
  /** Spot only: total time including waiting for capacity. Must be >= maxRuntimeSeconds. */
  readonly maxWaitSeconds: number;
}

export const DEFAULTS: JobDefaults = {
  modelId: 'Qwen/Qwen3-Embedding-0.6B',
  modelRevision: '97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3',
  dims: 0,
  outputDtype: 'float32',
  torchDtype: 'bfloat16',
  batchSize: 128,
  maxSeqLength: 512,
  chunkRows: 50_000,
  shardMaxBytes: 900 * 1024 * 1024,
  promptName: '',
  instanceType: 'ml.g6.xlarge',
  volumeSizeGb: 50,
  useSpot: true,
  maxRuntimeSeconds: 4 * 3600,
  maxWaitSeconds: 8 * 3600,
};

/** AWS Deep Learning Container, PyTorch 2.10 training, CUDA 13.0, Python 3.13, pinned by digest. */
export const DEFAULT_IMAGE =
  '763104351884.dkr.ecr.us-east-1.amazonaws.com/pytorch-training@sha256:13c7ceb8bf1ad52ca1b7f70c58677b79a2fc340c228785c0913725d50be4c2d6';

export interface EmbeddingJobsStackProps extends StackProps {
  readonly image?: string;
  readonly defaults?: Partial<JobDefaults>;
}

/** Splits "<account>.dkr.ecr.<region>.amazonaws.com/<repo>[:tag|@digest]" into its parts. */
export function parseEcrImage(image: string): { account: string; region: string; repository: string } {
  const match = /^(\d{12})\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com\/([^:@]+)/.exec(image);
  if (!match) throw new Error(`not an ECR image URI: ${image}`);
  return { account: match[1], region: match[2], repository: match[3] };
}

export class EmbeddingJobsStack extends Stack {
  readonly bucket: s3.Bucket;
  readonly stateMachine: sfn.StateMachine;

  constructor(scope: Construct, id: string, props: EmbeddingJobsStackProps = {}) {
    super(scope, id, props);
    const image = props.image ?? DEFAULT_IMAGE;
    const defaults: JobDefaults = { ...DEFAULTS, ...props.defaults };
    if (defaults.maxWaitSeconds < defaults.maxRuntimeSeconds) {
      throw new Error('maxWaitSeconds must be >= maxRuntimeSeconds');
    }

    // inputs/<run>/      id/text Parquet files uploaded by run.sh
    // outputs/<run>/     embeddings-NN.parquet + manifest.json written by the job
    // checkpoints/<job>/ finished chunks, restored after a Spot interruption
    // model-artifacts/   the empty model.tar.gz every Training job produces
    this.bucket = new s3.Bucket(this, 'Data', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      minimumTLSVersion: 1.2,
      objectOwnership: s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
      removalPolicy: RemovalPolicy.RETAIN,
      lifecycleRules: [
        { abortIncompleteMultipartUploadAfter: Duration.days(1) },
        { prefix: 'checkpoints/', expiration: Duration.days(30) },
        { prefix: 'model-artifacts/', expiration: Duration.days(30) },
      ],
    });

    const code = new Asset(this, 'JobCode', { path: path.join(here, '..', 'job', 'embed_job.py') });
    // The code channel holds one .py file whose name is the asset hash; find it instead of predicting it.
    const entrypoint = ['/bin/bash', '-c', 'exec python3 "$(find /opt/ml/input/data/code -name \'*.py\' -print -quit)"'];

    const jobRole = new iam.Role(this, 'TrainingJobRole', {
      description: 'Execution role for embedding Training jobs started by the EmbeddingJobs state machine',
      assumedBy: new iam.ServicePrincipal('sagemaker.amazonaws.com', {
        conditions: {
          StringEquals: { 'aws:SourceAccount': this.account },
          ArnLike: { 'aws:SourceArn': `arn:${this.partition}:sagemaker:${this.region}:${this.account}:training-job/*` },
        },
      }),
    });
    // Read only this job's code object, not the whole CDK asset bucket.
    jobRole.addToPolicy(new iam.PolicyStatement({
      actions: ['s3:GetObject'],
      resources: [code.bucket.arnForObjects(code.s3ObjectKey)],
    }));
    jobRole.addToPolicy(new iam.PolicyStatement({
      actions: ['s3:ListBucket'],
      resources: [code.bucket.bucketArn],
      conditions: { StringEquals: { 's3:prefix': code.s3ObjectKey } },
    }));
    this.bucket.grantRead(jobRole, 'inputs/*');
    this.bucket.grantPut(jobRole, 'outputs/*');
    this.bucket.grantPut(jobRole, 'model-artifacts/*');
    this.bucket.grantReadWrite(jobRole, 'checkpoints/*');
    const ecr = parseEcrImage(image);
    jobRole.addToPolicy(new iam.PolicyStatement({
      actions: ['ecr:BatchCheckLayerAvailability', 'ecr:BatchGetImage', 'ecr:GetDownloadUrlForLayer'],
      resources: [`arn:${this.partition}:ecr:${ecr.region}:${ecr.account}:repository/${ecr.repository}`],
    }));
    jobRole.addToPolicy(new iam.PolicyStatement({ actions: ['ecr:GetAuthorizationToken'], resources: ['*'] }));
    const trainingLogs = `arn:${this.partition}:logs:${this.region}:${this.account}:log-group:/aws/sagemaker/TrainingJobs`;
    jobRole.addToPolicy(new iam.PolicyStatement({
      actions: ['logs:CreateLogGroup', 'logs:CreateLogStream', 'logs:DescribeLogStreams', 'logs:PutLogEvents'],
      resources: [trainingLogs, `${trainingLogs}:log-stream:*`],
    }));
    jobRole.addToPolicy(new iam.PolicyStatement({
      actions: ['cloudwatch:PutMetricData'],
      resources: ['*'],
      conditions: { StringLike: { 'cloudwatch:namespace': '/aws/sagemaker/*' } },
    }));

    const bucketUri = (prefix: string) => `s3://${this.bucket.bucketName}/${prefix}`;
    const trainingJob = (spot: boolean) => new sfn.CustomState(this, spot ? 'RunOnSpot' : 'RunOnDemand', {
      stateJson: {
        Type: 'Task',
        Resource: `arn:${this.partition}:states:::sagemaker:createTrainingJob.sync`,
        Parameters: {
          'TrainingJobName.$': '$$.Execution.Name',
          RoleArn: jobRole.roleArn,
          AlgorithmSpecification: {
            TrainingImage: image,
            TrainingInputMode: 'File',
            ContainerEntrypoint: entrypoint,
          },
          InputDataConfig: [
            {
              ChannelName: 'code',
              InputMode: 'File',
              DataSource: { S3DataSource: { S3DataType: 'S3Prefix', S3DataDistributionType: 'FullyReplicated', S3Uri: code.s3ObjectUrl } },
            },
            {
              ChannelName: 'texts',
              InputMode: 'File',
              DataSource: {
                S3DataSource: {
                  S3DataType: 'S3Prefix',
                  S3DataDistributionType: 'FullyReplicated',
                  'S3Uri.$': `States.Format('${bucketUri('{}')}', $.args.inputPrefix)`,
                },
              },
            },
          ],
          OutputDataConfig: { S3OutputPath: bucketUri('model-artifacts/') },
          ResourceConfig: { 'InstanceType.$': '$.args.instanceType', InstanceCount: 1, 'VolumeSizeInGB.$': '$.args.volumeSizeGb' },
          StoppingCondition: spot
            ? { 'MaxRuntimeInSeconds.$': '$.args.maxRuntimeSeconds', 'MaxWaitTimeInSeconds.$': '$.args.maxWaitSeconds' }
            : { 'MaxRuntimeInSeconds.$': '$.args.maxRuntimeSeconds' },
          EnableManagedSpotTraining: spot,
          CheckpointConfig: {
            'S3Uri.$': `States.Format('${bucketUri('checkpoints/{}/')}', $$.Execution.Name)`,
            LocalPath: '/opt/ml/checkpoints',
          },
          Environment: {
            'JOB_NAME.$': '$$.Execution.Name',
            'MODEL_ID.$': '$.args.modelId',
            'MODEL_REVISION.$': '$.args.modelRevision',
            'OUTPUT_S3_URI.$': `States.Format('${bucketUri('{}')}', $.args.outputPrefix)`,
            'DIMS.$': "States.Format('{}', $.args.dims)",
            'OUTPUT_DTYPE.$': '$.args.outputDtype',
            'TORCH_DTYPE.$': '$.args.torchDtype',
            'BATCH_SIZE.$': "States.Format('{}', $.args.batchSize)",
            'MAX_SEQ_LENGTH.$': "States.Format('{}', $.args.maxSeqLength)",
            'CHUNK_ROWS.$': "States.Format('{}', $.args.chunkRows)",
            'SHARD_MAX_BYTES.$': "States.Format('{}', $.args.shardMaxBytes)",
            'PROMPT_NAME.$': '$.args.promptName',
          },
          Tags: [{ Key: 'project', Value: 'embedding-jobs' }],
        },
        // The .sync result arrives before SageMaker fills in TrainingTimeInSeconds and
        // BillableTimeInSeconds (they come back null), so run.sh reads those from DescribeTrainingJob.
        ResultSelector: {
          'TrainingJobName.$': '$.TrainingJobName',
          'TrainingJobStatus.$': '$.TrainingJobStatus',
        },
        ResultPath: '$.job',
      },
    });

    const failed = new sfn.Fail(this, 'JobFailed', { errorPath: '$.error.Error', causePath: '$.error.Cause' });
    const done = new sfn.Pass(this, 'Done', {
      parameters: {
        'job.$': '$.job',
        'output.$': `States.Format('${bucketUri('{}')}', $.args.outputPrefix)`,
      },
    });
    const spotJob = trainingJob(true).addCatch(failed, { resultPath: '$.error' }).next(done);
    const onDemandJob = trainingJob(false).addCatch(failed, { resultPath: '$.error' }).next(done);

    const loadDefaults = new sfn.Pass(this, 'LoadDefaults', { result: sfn.Result.fromObject(defaults), resultPath: '$.defaults' });
    const mergeInput = new sfn.Pass(this, 'MergeInput', {
      parameters: { 'args.$': 'States.JsonMerge($.defaults, $$.Execution.Input, false)' },
    });
    const missingPrefixes = new sfn.Fail(this, 'MissingPrefixes', {
      error: 'InvalidInput',
      cause: 'execution input needs "inputPrefix" and "outputPrefix" (keys under the stack bucket)',
    });
    const definition = loadDefaults
      .next(mergeInput)
      .next(new sfn.Choice(this, 'CheckInput')
        .when(sfn.Condition.or(sfn.Condition.isNotPresent('$.args.inputPrefix'), sfn.Condition.isNotPresent('$.args.outputPrefix')), missingPrefixes)
        .when(sfn.Condition.booleanEquals('$.args.useSpot', true), spotJob)
        .otherwise(onDemandJob));

    this.stateMachine = new sfn.StateMachine(this, 'EmbeddingJob', {
      comment: 'Embeds an id/text Parquet table with a sentence-transformers model on one GPU Training job',
      definitionBody: sfn.DefinitionBody.fromChainable(definition),
      tracingEnabled: true,
      logs: {
        destination: new logs.LogGroup(this, 'StateMachineLogs', {
          retention: logs.RetentionDays.ONE_MONTH,
          removalPolicy: RemovalPolicy.DESTROY,
        }),
        level: sfn.LogLevel.ALL,
        includeExecutionData: true,
      },
    });
    const sfnRole = this.stateMachine.role;
    sfnRole.addToPrincipalPolicy(new iam.PolicyStatement({
      actions: ['sagemaker:CreateTrainingJob', 'sagemaker:DescribeTrainingJob', 'sagemaker:StopTrainingJob', 'sagemaker:AddTags'],
      resources: [`arn:${this.partition}:sagemaker:${this.region}:${this.account}:training-job/*`],
    }));
    sfnRole.addToPrincipalPolicy(new iam.PolicyStatement({
      actions: ['events:PutTargets', 'events:PutRule', 'events:DescribeRule'],
      resources: [`arn:${this.partition}:events:${this.region}:${this.account}:rule/StepFunctionsGetEventsForSageMakerTrainingJobsRule`],
    }));
    sfnRole.addToPrincipalPolicy(new iam.PolicyStatement({
      actions: ['iam:PassRole'],
      resources: [jobRole.roleArn],
      conditions: { StringEquals: { 'iam:PassedToService': 'sagemaker.amazonaws.com' } },
    }));

    new CfnOutput(this, 'BucketName', { value: this.bucket.bucketName });
    new CfnOutput(this, 'StateMachineArn', { value: this.stateMachine.stateMachineArn });

    // cdk-nag acknowledgments; each covers the construct and everything under it.
    Validations.of(this.bucket).acknowledge({
      id: 'AwsSolutions-S1',
      reason: "Private batch-job bucket written only by this stack's roles; CloudTrail records API access.",
    });
    Validations.of(jobRole).acknowledge({
      id: 'AwsSolutions-IAM5',
      reason: 'Object access is limited to the inputs/, outputs/, checkpoints/ and model-artifacts/ prefixes and the job code asset; ' +
        'log streams are created per job; ecr:GetAuthorizationToken and cloudwatch:PutMetricData do not support resource scoping ' +
        '(PutMetricData is limited to /aws/sagemaker/* namespaces).',
    });
    Validations.of(sfnRole).acknowledge({
      id: 'AwsSolutions-IAM5',
      reason: 'Training job names are chosen per execution, so the role needs training-job/* in this account and region; ' +
        'the X-Ray and log delivery statements are generated by CDK and do not support resource scoping.',
    });
  }
}
