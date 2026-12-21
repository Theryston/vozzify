import assert from 'node:assert/strict';
import test from 'node:test';
import { parameter } from './credentials.ts';
import { createLogging } from './logging.ts';

function declarations(overrides) {
  const resources = new Map();
  class Resource {
    constructor(id, args, options) {
      assert.ok(!resources.has(id), id);
      resources.set(id, { ...args, options });
      this.name = args.name;
      this.id = id;
      this.secret = `private-${id}`;
      this.arn = `arn:${args.logGroupName}:log-stream:${args.name}`;
    }
  }
  globalThis.$util = {
    jsonStringify: JSON.stringify,
    secret: (value) => ({ encrypted: value }),
  };
  globalThis.aws = {
    cloudwatch: {
      LogGroup: Resource,
      LogStream: Resource,
      MetricAlarm: Resource,
      LogMetricFilter: Resource,
      Dashboard: Resource,
      QueryDefinition: Resource,
    },
    iam: { User: Resource, UserPolicy: Resource, AccessKey: Resource },
    ssm: { Parameter: Resource },
  };
  createLogging({
    parameter,
    active: true,
    alarms: true,
    topic: { arn: 'arn:alerts' },
    ...overrides,
  });
  return resources;
}

const byHost = {
  Api: ['api', 'web', 'caddy', 'redis-web', 'system-api'],
  Data: ['postgres', 'redis-api', 'sonic', 'backup', 'system-data'],
};

test('log writers may only append to their own five named streams', () => {
  const plan = declarations();
  for (const [host, services] of Object.entries(byHost)) {
    const role = plan.get(`${host}LogsWriter`).name;
    const access = plan.get(`${host}LogsKey`);
    const permissions = plan.get(`${host}LogsPermissions`);
    assert.equal(access.status, 'Active');
    assert.equal(access.user, role);
    assert.equal(permissions.user, role);
    assert.deepEqual(JSON.parse(permissions.policy).Statement, [
      {
        Effect: 'Allow',
        Action: ['logs:CreateLogStream', 'logs:PutLogEvents'],
        Resource: services.map(
          (service) => `arn:/vozzify/prod/${service}:log-stream:lightsail`,
        ),
      },
    ]);
    for (const suffix of ['KeyId', 'Secret']) {
      const id = `${host}Logs${suffix}`;
      const param = plan.get(id);
      assert.equal(param.name, `/vozzify/production/${id}`);
      assert.equal(param.type, 'SecureString');
      assert.ok(param.options.protect);
      assert.equal(
        param.value.encrypted,
        `${suffix === 'Secret' ? 'private-' : ''}${host}LogsKey`,
      );
    }
  }
});

test('shutdown keeps finite Standard logs but disables writes and monitoring', () => {
  const plan = declarations({ active: false });
  const retention = {};
  for (const [id, resource] of plan) {
    if (id.endsWith('HostLogs')) {
      assert.equal(resource.logGroupClass, 'STANDARD');
      assert.ok(resource.options.protect && resource.options.retainOnDelete);
      retention[resource.name.split('/').at(-1)] = resource.retentionInDays;
    }
    assert.doesNotMatch(id, /Quota|Stopped|BudgetLimited|Dashboard|All|Errors/);
  }
  assert.deepEqual(retention, {
    api: 30,
    web: 30,
    caddy: 7,
    'redis-web': 14,
    'system-api': 7,
    postgres: 14,
    'redis-api': 14,
    sonic: 14,
    backup: 30,
    'system-data': 7,
  });
  for (const host of Object.keys(byHost)) {
    assert.equal(plan.get(`${host}LogsKey`).status, 'Inactive');
  }
});

test('both quota filters publish the same dimensionless alarm metric', () => {
  const plan = declarations();
  const alarm = plan.get('LogsBudgetLimited');
  for (const host of Object.keys(byHost)) {
    const filter = plan.get(`${host}LogsQuota`);
    assert.equal(
      filter.logGroupName,
      `/vozzify/prod/system-${host.toLowerCase()}`,
    );
    assert.equal(filter.pattern, '{ $.event = "quota_exceeded" }');
    assert.deepEqual(filter.metricTransformation, {
      namespace: 'Vozzify/Logs',
      name: 'BudgetLimited',
      value: '1',
    });
    assert.equal(alarm.metricName, filter.metricTransformation.name);
    assert.equal(alarm.namespace, filter.metricTransformation.namespace);
  }
  assert.equal(alarm.statistic, 'Sum');
  assert.equal(alarm.period, 300);
  assert.equal(alarm.threshold, 1);
  assert.equal(alarm.comparisonOperator, 'GreaterThanOrEqualToThreshold');
  assert.equal(alarm.treatMissingData, 'notBreaching');
  assert.deepEqual(alarm.alarmActions, ['arn:alerts']);
});

test('heartbeat alarms wait for initial delivery and detect two hours of silence', () => {
  const initial = declarations({ alarms: false });
  const plan = declarations();
  for (const host of Object.keys(byHost)) {
    const id = `${host}LogsStopped`;
    assert.ok(!initial.has(id));
    const alarm = plan.get(id);
    assert.equal(alarm.metricName, 'IncomingLogEvents');
    assert.equal(alarm.namespace, 'AWS/Logs');
    assert.equal(
      alarm.dimensions.LogGroupName,
      plan.get(`${host}LogsQuota`).logGroupName,
    );
    assert.equal(alarm.period * alarm.evaluationPeriods, 7200);
    assert.equal(alarm.datapointsToAlarm, alarm.evaluationPeriods);
    assert.equal(alarm.comparisonOperator, 'LessThanThreshold');
    assert.equal(alarm.treatMissingData, 'breaching');
    assert.deepEqual(alarm.alarmActions, ['arn:alerts']);
  }
});

test('dashboard reads service metrics only and log scans are on demand', () => {
  const plan = declarations();
  const { widgets } = JSON.parse(plan.get('HostLogsDashboard').dashboardBody);
  assert.equal(widgets.length, 2);
  for (const { type, properties } of widgets) {
    assert.equal(type, 'metric');
    assert.equal(properties.region, 'sa-east-1');
    assert.equal(properties.metrics.length, 10);
    for (const [namespace, name, dimension] of properties.metrics) {
      assert.equal(namespace, 'AWS/Logs');
      assert.match(name, /^(IncomingBytes|IncomingLogEvents)$/);
      assert.equal(dimension, 'LogGroupName');
    }
  }
  const all = plan.get('HostLogsAll');
  const errors = plan.get('HostLogsErrors');
  assert.deepEqual(all.logGroupNames, errors.logGroupNames);
  assert.equal(all.logGroupNames.length, 11);
  assert.ok(all.logGroupNames.includes('/aws/lambda/vozzify-backup-monitor'));
  assert.match(errors.queryString, /filter level.*@message/);
  assert.doesNotMatch(all.queryString, /filter/);
});
