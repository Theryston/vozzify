import assert from 'node:assert/strict';
import {
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';

import { createWeb } from '../web.ts';
import { prepareServer } from './prepare-server.mjs';

class Nextjs {
  constructor(name, args) {
    this.name = name;
    this.args = args;
  }
}
globalThis.sst = { aws: { Nextjs } };
globalThis.$output = (value) => ({ apply: (fn) => fn(value) });
globalThis.$interpolate = String.raw;
const input = {
  subnets: ['private'],
  securityGroups: ['server'],
  apiIp: '10.0.0.2',
  redisPassword: $output('p@ss/word'),
  revalidateSecret: 'private',
};

test('preview keeps DNS and analytics off, secrets stay on the server', () => {
  const { args } = createWeb(input);
  assert.equal(args.domain, undefined);
  assert.equal(args.server.architecture, 'arm64');
  assert.deepEqual(args.environment, {
    NEXT_PUBLIC_API_URL: 'https://api.vozzify.com',
    NEXT_PUBLIC_SITE_URL: 'https://vozzify.com',
    NEXT_PUBLIC_GTM_ENABLED: 'false',
  });
  const server = {
    environment: {
      CACHE_BUCKET_NAME: 'cache',
      REVALIDATION_QUEUE_URL: 'https://sqs.sa-east-1.amazonaws.com/123/queue',
    },
  };
  args.transform.server(server);
  assert.deepEqual(server.environment, {
    CACHE_BUCKET_NAME: 'cache',
    REVALIDATION_QUEUE_URL: 'https://sqs.sa-east-1.api.aws/123/queue',
    AWS_USE_DUALSTACK_ENDPOINT: 'true',
    API_URL: 'http://10.0.0.2:3333',
    CACHE_REDIS_URL: 'redis://:p%40ss%2Fword@10.0.0.2:6380',
    REVALIDATE_SECRET: 'private',
  });
  assert.deepEqual(server.vpc.privateSubnets, input.subnets);
  const lambda = { vpcConfig: { securityGroupIds: input.securityGroups } };
  server.transform.function(lambda);
  assert.deepEqual(lambda.vpcConfig, {
    securityGroupIds: ['server'],
    ipv6AllowedForDualStack: true,
  });
});

test('the existing certificate enables the apex without changing external DNS', () => {
  const { args } = createWeb({ ...input, domainCertificate: 'cert' });
  assert.deepEqual(args.domain, {
    name: 'vozzify.com',
    dns: false,
    cert: 'cert',
  });
  assert.equal(args.environment.NEXT_PUBLIC_GTM_ENABLED, 'true');
  const server = {};
  args.transform.server(server);
  assert.equal('REVALIDATION_QUEUE_URL' in server.environment, false);
  assert.throws(() => server.transform.function({}), /dual-stack subnets/);
});

test('the server bundle drops local env files and restores both Redis handlers', (t) => {
  const output = mkdtempSync(join(tmpdir(), 'web-test-'));
  t.after(() => rmSync(output, { recursive: true }));
  const server = join(output, 'server-functions/default/apps/web');
  mkdirSync(join(server, '.next'), { recursive: true });
  const file = join(server, '.env.production.local');
  writeFileSync(file, 'local');
  const handler = '../cache-handlers/redis.ts';
  const cacheHandlers = { default: handler, remote: handler };
  writeFileSync(
    join(server, '.next/required-server-files.json'),
    JSON.stringify({ config: { cacheHandlers } }),
  );
  const entry = join(server, 'index.mjs');
  const override = 'cacheHandlers:{default:a$}';
  writeFileSync(
    entry,
    `{cacheHandler:z,${override},experimental:{${override}}}`,
  );
  prepareServer(output);
  assert.throws(() => readFileSync(file), { code: 'ENOENT' });
  const restored = `cacheHandlers:${JSON.stringify(cacheHandlers)}`;
  assert.equal(
    readFileSync(entry, 'utf8'),
    `{cacheHandler:z,${restored},experimental:{${restored}}}`,
  );
  assert.throws(() => prepareServer(output), /OpenNext overrides changed/);
});
