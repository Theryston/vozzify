type DeliveryPlan = {
  accountId: string;
  active: boolean;
  parameter: typeof import('./credentials').parameter;
};

function deliveryBucket(accountId: string) {
  const bucket = new aws.s3.BucketV2(
    'DeliveryBucket',
    { bucket: `vozzify-delivery-${accountId}`, forceDestroy: false },
    { protect: true, retainOnDelete: true },
  );
  new aws.s3.BucketPublicAccessBlock('PrivateDelivery', {
    bucket: bucket.id,
    blockPublicAcls: true,
    blockPublicPolicy: true,
    ignorePublicAcls: true,
    restrictPublicBuckets: true,
  });
  new aws.s3.BucketServerSideEncryptionConfigurationV2('EncryptedDelivery', {
    bucket: bucket.id,
    rules: [{ applyServerSideEncryptionByDefault: { sseAlgorithm: 'AES256' } }],
  });
  new aws.s3.BucketLifecycleConfigurationV2('ExpireDeliveryResults', {
    bucket: bucket.id,
    rules: [
      {
        id: 'results',
        status: 'Enabled',
        filter: { prefix: 'production/results/' },
        expiration: { days: 7 },
      },
    ],
  });
  new aws.s3.BucketPolicy('DeliveryRequiresTls', {
    bucket: bucket.id,
    policy: $util.jsonStringify({
      Version: '2012-10-17',
      Statement: [
        {
          Effect: 'Deny',
          Action: 's3:*',
          Principal: '*',
          Resource: [bucket.arn, $interpolate`${bucket.arn}/*`],
          Condition: { Bool: { 'aws:SecureTransport': 'false' } },
        },
      ],
    }),
  });
  return bucket;
}

// The publisher cannot mark a release successful. The host cannot request
// a new release or access any other bucket, including database backups.
function permissions(bucket: aws.s3.BucketV2, caller: 'github' | 'host') {
  const desired = $interpolate`${bucket.arn}/production/desired.json`;
  const receipts = [
    $interpolate`${bucket.arn}/production/current.json`,
    $interpolate`${bucket.arn}/production/results/*`,
  ];
  const [read, write] =
    caller === 'github' ? [receipts, desired] : [desired, receipts];
  return $util.jsonStringify({
    Version: '2012-10-17',
    Statement: [
      { Effect: 'Allow', Action: 's3:GetObject', Resource: read },
      { Effect: 'Allow', Action: 's3:PutObject', Resource: write },
    ],
  });
}

function publisher(bucket: aws.s3.BucketV2, active: boolean) {
  const issuer = 'token.actions.githubusercontent.com';
  const audience = 'sts.amazonaws.com';
  const provider = new aws.iam.OpenIdConnectProvider('GitHubActions', {
    url: `https://${issuer}`,
    clientIdLists: [audience],
  });
  const role = new aws.iam.Role('DeliveryPublisher', {
    name: 'vozzify-production-delivery',
    assumeRolePolicy: $util.jsonStringify({
      Version: '2012-10-17',
      Statement: [
        {
          Effect: active ? 'Allow' : 'Deny',
          Principal: { Federated: provider.arn },
          Action: 'sts:AssumeRoleWithWebIdentity',
          Condition: {
            StringEquals: {
              [`${issuer}:aud`]: audience,
              [`${issuer}:sub`]:
                'repo:Theryston@72868196/vozzify@1390971087:ref:refs/heads/main',
            },
          },
        },
      ],
    }),
  });
  new aws.iam.RolePolicy('DeliveryPublishAccess', {
    role: role.name,
    policy: permissions(bucket, 'github'),
  });
  return role;
}

export function createDelivery(plan: DeliveryPlan) {
  const bucket = deliveryBucket(plan.accountId);
  const role = publisher(bucket, plan.active);
  const host = new aws.iam.User('DeliveryHost', {
    name: 'vozzify-delivery-host',
  });
  new aws.iam.UserPolicy('DeliveryHostAccess', {
    user: host.name,
    policy: permissions(bucket, 'host'),
  });
  const key = new aws.iam.AccessKey('DeliveryHostKey', {
    user: host.name,
    status: plan.active ? 'Active' : 'Inactive',
  });
  plan.parameter('DeliveryKeyId', key.id);
  plan.parameter('DeliverySecret', key.secret);
  return { deliveryBucket: bucket.id, deliveryRoleArn: role.arn };
}
