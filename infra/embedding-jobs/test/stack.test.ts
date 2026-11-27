import assert from 'node:assert/strict';
import { test } from 'node:test';
import { App, Validations } from 'aws-cdk-lib';
import { Match, Template } from 'aws-cdk-lib/assertions';
import { AwsSolutionsChecks } from 'cdk-nag';
import { DEFAULTS, EmbeddingJobsStack, parseEcrImage } from '../lib/embedding-jobs-stack.ts';

function synth() {
  const app = new App();
  const stack = new EmbeddingJobsStack(app, 'Test', { env: { account: '111111111111', region: 'us-east-1' } });
  return { stack, template: Template.fromStack(stack) };
}

test('cdk-nag AwsSolutions pack passes (synthesis throws on any unacknowledged violation)', () => {
  const app = new App();
  Validations.of(app).addPlugins(new AwsSolutionsChecks(app));
  new EmbeddingJobsStack(app, 'Nag', { env: { account: '111111111111', region: 'us-east-1' } });
  assert.doesNotThrow(() => app.synth());
});

test('bucket is private, encrypted and TLS-only', () => {
  const { template } = synth();
  template.hasResourceProperties('AWS::S3::Bucket', {
    PublicAccessBlockConfiguration: { BlockPublicAcls: true, BlockPublicPolicy: true, IgnorePublicAcls: true, RestrictPublicBuckets: true },
    BucketEncryption: { ServerSideEncryptionConfiguration: [{ ServerSideEncryptionByDefault: { SSEAlgorithm: 'AES256' } }] },
  });
  template.hasResourceProperties('AWS::S3::BucketPolicy', {
    PolicyDocument: { Statement: Match.arrayWith([Match.objectLike({ Effect: 'Deny', Condition: { Bool: { 'aws:SecureTransport': 'false' } } })]) },
  });
});

test('SageMaker trust policy has confused-deputy conditions', () => {
  const { template } = synth();
  template.hasResourceProperties('AWS::IAM::Role', {
    AssumeRolePolicyDocument: {
      Statement: [Match.objectLike({
        Principal: { Service: 'sagemaker.amazonaws.com' },
        Condition: Match.objectLike({ StringEquals: { 'aws:SourceAccount': '111111111111' } }),
      })],
    },
  });
});

test('PassRole is limited to SageMaker', () => {
  const { template } = synth();
  template.hasResourceProperties('AWS::IAM::Policy', {
    PolicyDocument: {
      Statement: Match.arrayWith([Match.objectLike({
        Action: 'iam:PassRole',
        Condition: { StringEquals: { 'iam:PassedToService': 'sagemaker.amazonaws.com' } },
      })]),
    },
  });
});

test('state machine runs a Spot job with checkpoints and an on-demand fallback branch', () => {
  const { stack, template } = synth();
  const machines = template.findResources('AWS::StepFunctions::StateMachine');
  const [machine] = Object.values(machines);
  const definition = JSON.parse(stack.resolve(machine.Properties.DefinitionString)['Fn::Join'][1]
    .map((part: unknown) => (typeof part === 'string' ? part : 'TOKEN')).join(''));
  const spot = definition.States.RunOnSpot;
  const onDemand = definition.States.RunOnDemand;
  assert.equal(spot.Resource.endsWith(':states:::sagemaker:createTrainingJob.sync'), true);
  assert.equal(spot.Parameters.EnableManagedSpotTraining, true);
  assert.equal(spot.Parameters.CheckpointConfig.LocalPath, '/opt/ml/checkpoints');
  assert.ok(spot.Parameters.StoppingCondition['MaxWaitTimeInSeconds.$']);
  assert.equal(onDemand.Parameters.EnableManagedSpotTraining, false);
  assert.equal(onDemand.Parameters.StoppingCondition['MaxWaitTimeInSeconds.$'], undefined);
  assert.equal(definition.States.LoadDefaults.Result.modelRevision, DEFAULTS.modelRevision);
  assert.match(spot.Parameters.AlgorithmSpecification.TrainingImage, /@sha256:[0-9a-f]{64}$/);
});

test('parseEcrImage splits DLC URIs', () => {
  assert.deepEqual(parseEcrImage('763104351884.dkr.ecr.us-east-1.amazonaws.com/pytorch-training:2.10.0-gpu'),
    { account: '763104351884', region: 'us-east-1', repository: 'pytorch-training' });
  assert.throws(() => parseEcrImage('docker.io/library/python:3.13'));
});
