#!/usr/bin/env node
import { App, Tags, Validations } from 'aws-cdk-lib';
import { AwsSolutionsChecks } from 'cdk-nag';
import { EmbeddingJobsStack } from '../lib/embedding-jobs-stack.ts';

const app = new App();
const stackName = app.node.tryGetContext('stackName') ?? 'EmbeddingJobs';
new EmbeddingJobsStack(app, 'EmbeddingJobs', {
  stackName,
  description: 'GPU embedding jobs: Step Functions + SageMaker Training (valkey-workshops-code/infra/embedding-jobs)',
  env: {
    account: process.env.CDK_DEFAULT_ACCOUNT,
    region: process.env.CDK_DEFAULT_REGION ?? 'us-east-1',
  },
});
Tags.of(app).add('project', 'embedding-jobs');
Validations.of(app).addPlugins(new AwsSolutionsChecks(app, { verbose: true }));
