import { readFileSync } from 'node:fs';
import { join } from 'node:path';

type WebInput = {
  subnets: $util.Input<string>[];
  securityGroups: $util.Input<string>[];
  apiIp: $util.Output<string>;
  redisPassword: $util.Output<string>;
  revalidateSecret: $util.Output<string>;
  domainCertificate?: string;
};

// CloudFront supplies the address of the connecting proxy in event.viewer.ip.
// Never trust client-supplied forwarding headers to authorize the origin.
function cloudflareOnly() {
  const dir =
    typeof $cli === 'undefined' ? import.meta.dirname : $cli.paths.root;
  const prefixes = readFileSync(join(dir, 'cloudflare-ips-v4.txt'), 'utf8')
    .trim()
    .split(/\s+/)
    .map((cidr) => {
      const [ip, mask] = cidr.split('/');
      if (!ip || !mask || Number(mask) < 1 || Number(mask) > 32)
        throw new Error('Invalid Cloudflare IPv4 prefix');
      const shift = 32 - Number(mask);
      const address = ip.split('.').reduce((n, v) => n * 256 + Number(v), 0);
      return [address >>> shift, shift];
    });
  // https://www.cloudflare.com/ips-v6 lists six /32s and 2a06:98c0::/29.
  return `
    const proxy = event.viewer.ip;
    const v6 = /^(2400:cb00|2606:4700|2803:f800|2405:(b500|8100)|2a06:98c[0-7]|2c0f:f248):/i.test(proxy);
    const v4 = proxy.split('.').reduce((n,v) => n * 256 + Number(v), 0);
    const allowed = v6 || (proxy.indexOf(':') < 0 &&
      ${JSON.stringify(prefixes)}.some(p => (v4 >>> p[1]) === p[0]));
    if (!allowed || event.request.headers.host.value.toLowerCase() !== 'vozzify.com')
      return {statusCode: 403, statusDescription: 'Forbidden'};
  `;
}

function viewerRequest(production: boolean) {
  // Origin Access Control replaces Authorization with its own AWS signature.
  // Only carry the original single value for the revalidation endpoint.
  return `
    ${production ? cloudflareOnly() : ''}
    const hdr = event.request.headers;
    delete hdr['x-vozzify-authorization'];
    if (event.request.uri === '/api/revalidate' && event.request.method === 'POST' &&
        hdr.authorization && !hdr.authorization.multiValue)
      hdr['x-vozzify-authorization'] = {value: hdr.authorization.value};
  `;
}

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
    protection: 'oac-with-edge-signing',
    edge: { viewerRequest: { injection: viewerRequest(Boolean(cert)) } },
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
