import assert from 'node:assert/strict';
import test from 'node:test';
import { createMonitor } from '../monitor.ts';

// Record declarations locally without loading provider clients or using AWS.
const resources = new Map();
class Resource {
  constructor(name, args) {
    this.id = name;
    this.arn = `arn:${name}`;
    this.name = args.name ?? name;
    resources.set(name, args);
  }
}

globalThis.aws = {
  iam: { Role: Resource, RolePolicy: Resource },
  lambda: {
    Function: Resource,
    Permission: Resource,
    FunctionEventInvokeConfig: Resource,
  },
  cloudwatch: {
    EventRule: Resource,
    EventTarget: Resource,
    LogGroup: Resource,
    MetricAlarm: Resource,
  },
};
globalThis.$util = {
  jsonStringify: JSON.stringify,
  asset: { AssetArchive: class {} },
};
globalThis.$asset = (path) => path;
globalThis.$interpolate = String.raw;
createMonitor({ id: 'db', arn: 'arn:db' }, { arn: 'arn:topic' });

test('monitor can list only hourly keys and cannot read a dump', () => {
  const { Statement } = JSON.parse(
    resources.get('BackupMonitorPermissions').policy,
  );
  assert.deepEqual(Statement, [
    {
      Effect: 'Allow',
      Action: 's3:ListBucket',
      Resource: 'arn:db',
      Condition: { StringEquals: { 's3:prefix': 'hourly/' } },
    },
    {
      Effect: 'Allow',
      Action: ['logs:CreateLogStream', 'logs:PutLogEvents'],
      Resource: 'arn:BackupMonitorLogs:*',
    },
  ]);
});

test('only the five-minute schedule invokes the bucket monitor', () => {
  assert.equal(
    resources.get('BackupMonitorSchedule').scheduleExpression,
    'cron(0/5 * * * ? *)',
  );
  assert.equal(
    resources.get('AllowScheduledCheck').sourceArn,
    'arn:BackupMonitorSchedule',
  );
  assert.equal(resources.get('InvokeBackupMonitor').arn, 'arn:BackupMonitor');
  assert.deepEqual(resources.get('BackupMonitor').environment.variables, {
    BACKUP_BUCKET: 'db',
  });
});

test('both stale backups and missing checks trigger alarm and recovery notices', () => {
  const failure = resources.get('BackupMonitorErrors');
  const stopped = resources.get('BackupMonitorStopped');
  assert.equal(failure.metricName, 'Errors');
  assert.equal(failure.comparisonOperator, 'GreaterThanOrEqualToThreshold');
  assert.equal(stopped.metricName, 'Invocations');
  assert.equal(stopped.comparisonOperator, 'LessThanThreshold');
  assert.equal(stopped.treatMissingData, 'breaching');
  for (const alarm of [failure, stopped]) {
    assert.equal(alarm.threshold, 1);
    assert.equal(alarm.dimensions.FunctionName, 'vozzify-backup-monitor');
    assert.deepEqual(alarm.alarmActions, ['arn:topic']);
    assert.deepEqual(alarm.okActions, ['arn:topic']);
  }
});
