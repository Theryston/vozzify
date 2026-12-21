import { parameter } from './credentials';

function bucketForDumps() {
  const bucket = new aws.s3.BucketV2(
    'PostgresBackups',
    {
      bucketPrefix: 'vozzify-pg-',
      forceDestroy: false,
    },
    { protect: true, retainOnDelete: true },
  );
  new aws.s3.BucketPublicAccessBlock('PrivateBackups', {
    bucket: bucket.id,
    blockPublicAcls: true,
    blockPublicPolicy: true,
    ignorePublicAcls: true,
    restrictPublicBuckets: true,
  });
  new aws.s3.BucketServerSideEncryptionConfigurationV2('EncryptedDumps', {
    bucket: bucket.id,
    rules: [{ applyServerSideEncryptionByDefault: { sseAlgorithm: 'AES256' } }],
  });
  new aws.s3.BucketLifecycleConfigurationV2('RetainDumps', {
    bucket: bucket.id,
    rules: ['hourly', 'daily'].map((id) => ({
      id,
      status: 'Enabled',
      filter: { prefix: `${id}/` },
      expiration: { days: id === 'hourly' ? 2 : 30 },
      abortIncompleteMultipartUpload: { daysAfterInitiation: 1 },
    })),
  });
  new aws.s3.BucketPolicy('RequireTls', {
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

export function createBackups(offline: boolean) {
  const bucket = bucketForDumps();
  // Lightsail has no EC2 instance profile. Only the backup process gets this key.
  const user = new aws.iam.User('BackupWriter', {
    name: 'vozzify-backup-writer',
  });
  new aws.iam.UserPolicy('OnlyUploadDumps', {
    user: user.name,
    policy: $util.jsonStringify({
      Version: '2012-10-17',
      Statement: [
        {
          Effect: 'Allow',
          Action: 's3:PutObject',
          Resource: ['hourly', 'daily'].map(
            (prefix) => $interpolate`${bucket.arn}/${prefix}/*.dump`,
          ),
          Condition: {
            StringEquals: { 's3:x-amz-server-side-encryption': 'AES256' },
          },
        },
      ],
    }),
  });
  const key = new aws.iam.AccessKey('BackupWriterKey', {
    user: user.name,
    status: offline ? 'Inactive' : 'Active',
  });
  parameter('BackupKeyId', key.id);
  parameter('BackupSecret', key.secret);
  return bucket;
}
