function monitorRole(bucket: aws.s3.BucketV2, log: aws.cloudwatch.LogGroup) {
  const role = new aws.iam.Role('BackupMonitorRole', {
    assumeRolePolicy: JSON.stringify({
      Version: '2012-10-17',
      Statement: [
        {
          Effect: 'Allow',
          Action: 'sts:AssumeRole',
          Principal: { Service: 'lambda.amazonaws.com' },
        },
      ],
    }),
  });
  const policy = new aws.iam.RolePolicy('BackupMonitorPermissions', {
    role: role.id,
    policy: $util.jsonStringify({
      Version: '2012-10-17',
      Statement: [
        {
          Effect: 'Allow',
          Action: 's3:ListBucket',
          Resource: bucket.arn,
          Condition: { StringEquals: { 's3:prefix': 'hourly/' } },
        },
        {
          Effect: 'Allow',
          Action: ['logs:CreateLogStream', 'logs:PutLogEvents'],
          Resource: $interpolate`${log.arn}:*`,
        },
      ],
    }),
  });
  return { role, policy };
}

function schedule(fn: aws.lambda.Function) {
  const rule = new aws.cloudwatch.EventRule('BackupMonitorSchedule', {
    scheduleExpression: 'cron(0/5 * * * ? *)',
  });
  const permission = new aws.lambda.Permission('AllowScheduledCheck', {
    action: 'lambda:InvokeFunction',
    function: fn.name,
    principal: 'events.amazonaws.com',
    sourceArn: rule.arn,
  });
  const retries = new aws.lambda.FunctionEventInvokeConfig('MonitorRetries', {
    functionName: fn.name,
    maximumRetryAttempts: 0,
    maximumEventAgeInSeconds: 300,
  });
  new aws.cloudwatch.EventTarget(
    'InvokeBackupMonitor',
    {
      rule: rule.name,
      arn: fn.arn,
      retryPolicy: { maximumEventAgeInSeconds: 300, maximumRetryAttempts: 1 },
    },
    { dependsOn: [permission, retries] },
  );
}

function alarms(fn: aws.lambda.Function, topic: aws.sns.Topic) {
  const common = {
    namespace: 'AWS/Lambda',
    dimensions: { FunctionName: fn.name },
    statistic: 'Sum',
    threshold: 1,
    alarmActions: [topic.arn],
    okActions: [topic.arn],
  };
  new aws.cloudwatch.MetricAlarm('BackupMonitorErrors', {
    ...common,
    alarmDescription:
      'PostgreSQL backup older than 75 minutes or S3 check failed. Check the backup monitor logs and vozzify-backup.service.',
    metricName: 'Errors',
    comparisonOperator: 'GreaterThanOrEqualToThreshold',
    period: 300,
    evaluationPeriods: 2,
    datapointsToAlarm: 1,
    treatMissingData: 'notBreaching',
  });
  // Stopped schedules and throttled invocations cannot report handler errors.
  new aws.cloudwatch.MetricAlarm('BackupMonitorStopped', {
    ...common,
    alarmDescription:
      'No PostgreSQL backup checks. Inspect the EventBridge rule and Lambda invocation permissions.',
    metricName: 'Invocations',
    comparisonOperator: 'LessThanThreshold',
    period: 600,
    evaluationPeriods: 1,
    treatMissingData: 'breaching',
  });
}

export function createMonitor(bucket: aws.s3.BucketV2, topic: aws.sns.Topic) {
  const name = 'vozzify-backup-monitor';
  const log = new aws.cloudwatch.LogGroup('BackupMonitorLogs', {
    name: `/aws/lambda/${name}`,
    retentionInDays: 7,
  });
  const { role, policy } = monitorRole(bucket, log);
  const fn = new aws.lambda.Function(
    'BackupMonitor',
    {
      name,
      role: role.arn,
      runtime: 'python3.13',
      architectures: ['arm64'],
      handler: 'handler.handler',
      code: new $util.asset.AssetArchive({
        'handler.py': $asset('monitor/handler.py'),
      }),
      memorySize: 128,
      timeout: 30,
      environment: { variables: { BACKUP_BUCKET: bucket.id } },
    },
    { dependsOn: [policy] },
  );
  schedule(fn);
  alarms(fn, topic);
}
