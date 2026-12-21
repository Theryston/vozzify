import assert from 'node:assert/strict';
import test from 'node:test';
import { createAlerts } from './alerts.ts';
import { createHosts } from './compute.ts';
import { subnetBlock } from './network.ts';
import { validateSettings } from './settings.ts';
import openNext from './web/open-next.config.ts';

globalThis.$config = (config) => config;
const { default: stack } = await import('./sst.config.ts');
const settings = {
  account: '123456789012',
  sshIp: '192.0.2.1',
  alerts: 'alerts@example.org',
  mode: 'restore',
};
const resources = new Map();
class Resource {
  constructor(id, args, options) {
    resources.set(id, { args, options });
    this.name = args.name;
  }
}
globalThis.aws = {
  lightsail: {
    Instance: Resource,
    InstancePublicPorts: Resource,
    StaticIp: Resource,
    StaticIpAttachment: Resource,
  },
  sns: { Topic: Resource, TopicSubscription: Resource },
  budgets: { Budget: Resource },
};

test('only production in São Paulo can deploy and removal is guarded', () => {
  assert.throws(() => stack.app({ stage: 'dev' }));
  const app = stack.app({ stage: 'production' });
  assert.equal(app.providers.aws.region, 'sa-east-1');
  assert.equal(app.protect, true);
  assert.equal(app.removal, 'retain');
  assert.equal(openNext.imageOptimization.install, false);
});

test('restore limits ingress to the operator and protects the data disk', () => {
  createHosts(settings.sshIp, false);
  for (const id of ['Data', 'Api']) {
    assert.equal(resources.get(id).args.bundleId, 'micro_3_1');
    assert.equal(resources.get(id).options.protect, true);
    assert.deepEqual(resources.get(`${id}Firewall`).args.portInfos, [
      {
        fromPort: 22,
        toPort: 22,
        protocol: 'tcp',
        cidrs: ['192.0.2.1/32'],
        ipv6Cidrs: [],
      },
    ]);
  }
  assert.notEqual(
    resources.get('Api').args.name,
    resources.get('ApiAddress').args.name,
  );
  createHosts(settings.sshIp, true);
  assert.deepEqual(
    resources.get('ApiFirewall').args.portInfos.map((p) => p.fromPort),
    [22, 80, 443],
  );
  assert.equal(resources.get('DataFirewall').args.portInfos.length, 1);
});

test('rejects unsafe settings and requires a certificate before cutover', () => {
  assert.equal(validateSettings(settings).mode, 'restore');
  for (const change of [
    { sshIp: '0.0.0.0/0' },
    { account: '' },
    { alerts: 'invalid' },
    { mode: 'public' },
    { mode: 'prod' },
  ]) {
    assert.throws(() => validateSettings({ ...settings, ...change }));
  }
  const certificate = 'arn:aws:acm:us-east-1:123456789012:certificate/abc';
  assert.equal(
    validateSettings({ ...settings, mode: 'public', certificate }).certificate,
    certificate,
  );
});

test('allocates separate /64 web subnets in the Amazon prefix', () => {
  assert.equal(
    subnetBlock('2600:1234:5678:ac00::/56', 1),
    '2600:1234:5678:ac01::/64',
  );
  assert.equal(subnetBlock('2600:1234:5678::/56', 2), '2600:1234:5678:2::/64');
  assert.throws(() => subnetBlock('2600:1234:5678::/48', 1));
});

test('alerts use actual and forecasted spend before credits', () => {
  createAlerts(settings.alerts);
  const { args } = resources.get('MonthlyBudget');
  assert.equal(args.limitAmount, '30');
  assert.equal(args.costTypes.includeCredit, false);
  assert.deepEqual(
    args.notifications.map((n) => n.notificationType),
    ['ACTUAL', 'FORECASTED'],
  );
  assert.equal(resources.get('BackupEmails').args.endpoint, settings.alerts);
});
