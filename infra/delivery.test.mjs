import assert from 'node:assert/strict';
import test from 'node:test';
import { parameter } from './credentials.ts';
import { createDelivery } from './delivery.ts';

const accountId = '123456789012';
const bucket = `vozzify-delivery-${accountId}`;
const bucketArn = `arn:aws:s3:::${bucket}`;
const roleName = 'vozzify-production-delivery';
const issuer = 'token.actions.githubusercontent.com';
const roleArn = `arn:aws:iam::${accountId}:role/${roleName}`;
const providerArn = `arn:aws:iam::${accountId}:oidc-provider/${issuer}`;

function declarations(active = true) {
  const resources = new Map();
  class Resource {
    constructor(id, args, options) {
      assert.ok(!resources.has(id), id);
      resources.set(id, { ...args, options });
      this.name = args.name;
      this.id = args.bucket ?? id;
      this.secret = `private-${id}`;
      this.arn = {
        DeliveryBucket: bucketArn,
        DeliveryPublisher: roleArn,
        GitHubActions: providerArn,
      }[id];
    }
  }
  const provider = new Proxy({}, { get: () => Resource });
  globalThis.aws = { s3: provider, iam: provider, ssm: provider };
  globalThis.$interpolate = String.raw;
  globalThis.$util = {
    jsonStringify: JSON.stringify,
    secret: (encrypted) => ({ encrypted }),
  };
  const outputs = createDelivery({ accountId, active, parameter });
  assert.deepEqual(outputs, {
    deliveryBucket: bucket,
    deliveryRoleArn: roleArn,
  });
  return resources;
}

test('only the immutable Vozzify main ref can publish with GitHub OIDC', () => {
  const plan = declarations();
  const provider = plan.get('GitHubActions');
  assert.equal(provider.url, `https://${issuer}`);
  assert.deepEqual(provider.clientIdLists, ['sts.amazonaws.com']);
  const role = plan.get('DeliveryPublisher');
  assert.equal(role.name, roleName);
  assert.deepEqual(JSON.parse(role.assumeRolePolicy).Statement, [
    {
      Effect: 'Allow',
      Principal: { Federated: providerArn },
      Action: 'sts:AssumeRoleWithWebIdentity',
      Condition: {
        StringEquals: {
          [`${issuer}:aud`]: 'sts.amazonaws.com',
          [`${issuer}:sub`]:
            'repo:Theryston@72868196/vozzify@1390971087:ref:refs/heads/main',
        },
      },
    },
  ]);
});

test('only the host can report success and only the workflow can request a release', () => {
  const plan = declarations();
  const host = plan.get('DeliveryHostAccess');
  const publisher = plan.get('DeliveryPublishAccess');
  assert.equal(host.user, plan.get('DeliveryHost').name);
  assert.equal(publisher.role, roleName);
  const desired = `${bucketArn}/production/desired.json`;
  const receipts = [
    `${bucketArn}/production/current.json`,
    `${bucketArn}/production/results/*`,
  ];
  assert.deepEqual(JSON.parse(host.policy).Statement, [
    { Effect: 'Allow', Action: 's3:GetObject', Resource: desired },
    { Effect: 'Allow', Action: 's3:PutObject', Resource: receipts },
  ]);
  assert.deepEqual(JSON.parse(publisher.policy).Statement, [
    { Effect: 'Allow', Action: 's3:GetObject', Resource: receipts },
    { Effect: 'Allow', Action: 's3:PutObject', Resource: desired },
  ]);
});

test('delivery enforces TLS and privacy and expires only results', () => {
  const plan = declarations();
  assert.equal(plan.get('DeliveryBucket').bucket, bucket);
  assert.equal(plan.get('DeliveryBucket').forceDestroy, false);
  const block = plan.get('PrivateDelivery');
  assert.ok(block.blockPublicAcls && block.blockPublicPolicy);
  assert.ok(block.ignorePublicAcls && block.restrictPublicBuckets);
  assert.deepEqual(plan.get('EncryptedDelivery').rules, [
    { applyServerSideEncryptionByDefault: { sseAlgorithm: 'AES256' } },
  ]);
  const policy = JSON.parse(plan.get('DeliveryRequiresTls').policy);
  assert.deepEqual(policy.Statement, [
    {
      Effect: 'Deny',
      Action: 's3:*',
      Principal: '*',
      Resource: [bucketArn, `${bucketArn}/*`],
      Condition: { Bool: { 'aws:SecureTransport': 'false' } },
    },
  ]);
  assert.deepEqual(plan.get('ExpireDeliveryResults').rules, [
    {
      id: 'results',
      status: 'Enabled',
      filter: { prefix: 'production/results/' },
      expiration: { days: 7 },
    },
  ]);
});

test('host credentials stay in SSM and both principals are disabled offline', () => {
  const plan = declarations();
  const key = plan.get('DeliveryHostKey');
  assert.equal(key.user, plan.get('DeliveryHost').name);
  assert.equal(key.status, 'Active');
  for (const suffix of ['KeyId', 'Secret']) {
    const param = plan.get(`Delivery${suffix}`);
    assert.equal(param.name, `/vozzify/production/Delivery${suffix}`);
    assert.equal(param.type, 'SecureString');
    assert.equal(
      param.value.encrypted,
      `${suffix === 'Secret' ? 'private-' : ''}DeliveryHostKey`,
    );
  }
  const offline = declarations(false);
  const role = offline.get('DeliveryPublisher');
  assert.equal(JSON.parse(role.assumeRolePolicy).Statement[0].Effect, 'Deny');
  assert.equal(offline.get('DeliveryHostKey').status, 'Inactive');
});
