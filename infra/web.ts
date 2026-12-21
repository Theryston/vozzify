type WebInput = {
  subnets: $util.Input<string>[];
  securityGroups: $util.Input<string>[];
  apiIp: $util.Output<string>;
  redisPassword: $util.Output<string>;
  revalidateSecret: $util.Output<string>;
  domainCertificate?: string;
};

function enableIpv6(args: aws.lambda.FunctionArgs): undefined {
  args.vpcConfig = $output(args.vpcConfig).apply((vpc) => {
    if (!vpc) throw new Error('The web server requires dual-stack subnets');
    return { ...vpc, ipv6AllowedForDualStack: true };
  });
}

function configureServer(
  args: sst.aws.FunctionArgs,
  input: WebInput,
): undefined {
  args.vpc = {
    privateSubnets: input.subnets,
    securityGroups: input.securityGroups,
  };
  args.transform = { ...args.transform, function: enableIpv6 };
  args.logging = { retention: '1 week' };
  // Only the server needs private credentials. Keep them out of the build,
  // static assets and image optimizer.
  args.environment = $output(args.environment).apply((env) => {
    const queue = env?.REVALIDATION_QUEUE_URL;
    // The SQS SDK uses the hostname from the QueueUrl, even in dual-stack mode.
    const queueUrl = queue?.replace(
      'sqs.sa-east-1.amazonaws.com',
      'sqs.sa-east-1.api.aws',
    );
    const password = input.redisPassword.apply(encodeURIComponent);
    return {
      ...env,
      ...(queueUrl && { REVALIDATION_QUEUE_URL: queueUrl }),
      AWS_USE_DUALSTACK_ENDPOINT: 'true',
      API_URL: $interpolate`http://${input.apiIp}:3333`,
      CACHE_REDIS_URL: $interpolate`redis://:${password}@${input.apiIp}:6380`,
      REVALIDATE_SECRET: input.revalidateSecret,
    };
  });
}

export function createWeb(input: WebInput) {
  const cert = input.domainCertificate;
  const logging = { retention: '3 days' } as const;
  return new sst.aws.Nextjs('Web', {
    path: '../apps/web',
    buildCommand: 'bash ../../infra/web/build.sh',
    domain: cert ? { name: 'vozzify.com', dns: false, cert } : undefined,
    environment: {
      NEXT_PUBLIC_API_URL: 'https://api.vozzify.com',
      NEXT_PUBLIC_SITE_URL: 'https://vozzify.com',
      NEXT_PUBLIC_GTM_ENABLED: cert ? 'true' : 'false',
    },
    server: { architecture: 'arm64', memory: '1024 MB', timeout: '25 seconds' },
    imageOptimization: { memory: '1024 MB' },
    transform: {
      server: (args) => configureServer(args, input),
      revalidationEventsSubscriber: { logging },
      revalidationSeeder: { logging },
    },
  });
}
