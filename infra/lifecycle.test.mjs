import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { createHosts } from './compute.ts';
import { createNetwork } from './network.ts';
import { operation } from './settings.ts';

function workspace(t) {
  const prior = process.cwd();
  const root = mkdtempSync(join(tmpdir(), 'vozzify-plan-'));
  t.after(() => {
    process.chdir(prior);
    rmSync(root, { recursive: true });
  });
  process.chdir(root);
  mkdirSync('.local');
}

test('only a matching account, phase and archived pair may change protection', (t) => {
  workspace(t);
  const account = '123456789012';
  assert.equal(operation(undefined, 'deploy', account), 'normal');
  assert.equal(operation('web-plan', 'diff', account), 'web-plan');
  assert.throws(() => operation('web-plan', 'deploy', account));
  assert.throws(() => operation('offline', 'deploy', account));
  const save = (archive) =>
    writeFileSync(
      '.local/shutdown.json',
      JSON.stringify({ account, phase: 'retire', archive }),
    );
  save({ postgres: 'pg' });
  assert.throws(() => operation('retire', 'deploy', account));
  save({ postgres: 'pg', redis: 'queue' });
  assert.throws(() => operation(undefined, 'deploy', account));
  assert.throws(() => operation('retire', 'deploy', '123456789013'));
  assert.throws(() => operation('offline', 'deploy', account));
  assert.equal(operation('retire', 'deploy', account), 'retire');
});

test('retirement closes public HTTP and removes only the compute deletion guards', () => {
  const resources = new Map();
  class Resource {
    constructor(name, args, options) {
      resources.set(name, { args, options });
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
  };
  createHosts('192.0.2.1', false, false);
  for (const name of ['Api', 'Data']) {
    assert.equal(resources.get(name).options.protect, false);
    assert.deepEqual(
      resources
        .get(`${name}Firewall`)
        .args.portInfos.map((port) => port.toPort),
      [22],
    );
  }
});

test('web CIDRs are released for the next installation', (t) => {
  workspace(t);
  writeFileSync(
    '.local/network.json',
    JSON.stringify({ vpc: 'vpc-1234', peer: 'pcx-4321' }),
  );
  const subnets = [];
  class NetworkResource {
    constructor(id, args, options) {
      this.id = id;
      this.vpcId = args.vpcId;
      this.ipv6CidrBlock = { apply: (fn) => fn('2600:abcd:1234:ac00::/56') };
      if (args.cidrBlock) subnets.push(options.retainOnDelete);
    }
  }
  globalThis.$interpolate = String.raw;
  globalThis.aws = { ec2: new Proxy({}, { get: () => NetworkResource }) };
  createNetwork('172.26.1.1');
  assert.deepEqual(subnets, [false, false]);
});
