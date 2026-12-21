const retention = {
  Api: { api: 30, web: 30, caddy: 7, 'redis-web': 14, 'system-api': 7 },
  Data: {
    postgres: 14,
    'redis-api': 14,
    sonic: 14,
    backup: 30,
    'system-data': 7,
  },
} as const;

type Host = keyof typeof retention;
type Plan = {
  active: boolean;
  alarms: boolean;
  topic: aws.sns.Topic;
  parameter: typeof import('./credentials').parameter;
};

function logDestination(service: string, retentionInDays: number) {
  const id = service
    .split('-')
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join('');
  const group = new aws.cloudwatch.LogGroup(
    `${id}HostLogs`,
    {
      name: `/vozzify/prod/${service}`,
      logGroupClass: 'STANDARD',
      retentionInDays,
    },
    { protect: true, retainOnDelete: true },
  );
  const stream = new aws.cloudwatch.LogStream(
    `${id}HostStream`,
    { logGroupName: group.name, name: 'lightsail' },
    { protect: true, retainOnDelete: true },
  );
  return { service, group, stream };
}

type Destination = ReturnType<typeof logDestination>;

const quotaMetric = { namespace: 'Vozzify/Logs', name: 'BudgetLimited' };

function quotaAlarm(topic: aws.sns.Topic) {
  new aws.cloudwatch.MetricAlarm('LogsBudgetLimited', {
    name: 'vozzify-logs-budget-limited',
    alarmDescription:
      'A host reached the hourly forwarding limit. Check system-api and system-data for quota_exceeded and inspect local logs.',
    namespace: quotaMetric.namespace,
    metricName: quotaMetric.name,
    statistic: 'Sum',
    threshold: 1,
    comparisonOperator: 'GreaterThanOrEqualToThreshold',
    period: 300,
    evaluationPeriods: 1,
    treatMissingData: 'notBreaching',
    alarmActions: [topic.arn],
  });
}

function credentials(host: Host, logs: Destination[], plan: Plan) {
  const user = new aws.iam.User(`${host}LogsWriter`, {
    name: `vozzify-${host.toLowerCase()}-logs-writer`,
  });
  new aws.iam.UserPolicy(`${host}LogsPermissions`, {
    user: user.name,
    policy: $util.jsonStringify({
      Version: '2012-10-17',
      Statement: [
        {
          Effect: 'Allow',
          // Fluent Bit attempts to create even a pre-provisioned stream.
          Action: ['logs:CreateLogStream', 'logs:PutLogEvents'],
          Resource: logs.map(({ stream }) => stream.arn),
        },
      ],
    }),
  });
  const key = new aws.iam.AccessKey(`${host}LogsKey`, {
    user: user.name,
    status: plan.active ? 'Active' : 'Inactive',
  });
  plan.parameter(`${host}LogsKeyId`, key.id);
  plan.parameter(`${host}LogsSecret`, key.secret);
}

function destinations(host: Host, plan: Plan) {
  const logs = Object.entries(retention[host]).map(([service, days]) =>
    logDestination(service, days),
  );
  credentials(host, logs, plan);
  if (!plan.active) return logs;
  const system = logs.find(({ service }) => service.startsWith('system-'));
  if (!system) throw new Error(`Missing system log group for ${host}`);
  // Both hosts share one metric. Avoid a series per container or hour.
  new aws.cloudwatch.LogMetricFilter(`${host}LogsQuota`, {
    name: 'vozzify-forwarding-limit',
    logGroupName: system.group.name,
    pattern: '{ $.event = "quota_exceeded" }',
    metricTransformation: { ...quotaMetric, value: '1' },
  });
  if (plan.alarms) {
    new aws.cloudwatch.MetricAlarm(`${host}LogsStopped`, {
      name: `vozzify-${host.toLowerCase()}-logs-stopped`,
      alarmDescription: `No system logs from the ${host} host for at least two hours. Check Fluent Bit and the log collector.`,
      namespace: 'AWS/Logs',
      metricName: 'IncomingLogEvents',
      dimensions: { LogGroupName: system.group.name },
      statistic: 'Sum',
      threshold: 1,
      comparisonOperator: 'LessThanThreshold',
      period: 300,
      evaluationPeriods: 24,
      datapointsToAlarm: 24,
      treatMissingData: 'breaching',
      alarmActions: [plan.topic.arn],
    });
  }
  return logs;
}

function dashboard(logs: Destination[]) {
  const widgets = ['IncomingBytes', 'IncomingLogEvents'].map((metric, i) => ({
    type: 'metric',
    x: 0,
    y: i * 7,
    width: 24,
    height: 7,
    properties: {
      title: i === 0 ? 'Log ingestion by service' : 'Log events by service',
      region: 'sa-east-1',
      view: 'timeSeries',
      stacked: true,
      stat: 'Sum',
      period: 3600,
      metrics: logs.map(({ group, service }) => [
        'AWS/Logs',
        metric,
        'LogGroupName',
        group.name,
        { label: service },
      ]),
    },
  }));
  new aws.cloudwatch.Dashboard('HostLogsDashboard', {
    dashboardName: 'vozzify-production-logs',
    dashboardBody: $util.jsonStringify({ start: '-P1D', widgets }),
  });
}

function queries(logs: Destination[]) {
  const logGroupNames = [
    ...logs.map(({ group }) => group.name),
    '/aws/lambda/vozzify-backup-monitor',
  ];
  for (const scope of ['All', 'Errors']) {
    new aws.cloudwatch.QueryDefinition(`HostLogs${scope}`, {
      name: `Vozzify/Production/${scope}`,
      logGroupNames,
      queryString: [
        'fields @timestamp, @log, service, level, message, @message',
        ...(scope === 'Errors'
          ? [
              'filter level like /(?i)error|fatal|panic/ or @message like /(?i)error|fatal|panic|exception|failed/',
            ]
          : []),
        'sort @timestamp desc',
        'limit 100',
      ].join('\n| '),
    });
  }
}

export function createLogging(plan: Plan) {
  const logs = [...destinations('Api', plan), ...destinations('Data', plan)];
  if (!plan.active) return;
  quotaAlarm(plan.topic);
  dashboard(logs);
  queries(logs);
}
