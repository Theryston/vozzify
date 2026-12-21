import { readFileSync } from 'node:fs';
import { join } from 'node:path';

// Reviewed copy of https://www.cloudflare.com/ips-v4. Keep the deployment
// independent of external requests and share this list with the AWS verifier.
function cloudflareSources() {
  const dir =
    typeof $cli === 'undefined' ? import.meta.dirname : $cli.paths.root;
  const sources = readFileSync(join(dir, 'cloudflare-ips-v4.txt'), 'utf8')
    .trim()
    .split(/\s+/);
  if (
    sources.includes('') ||
    sources.includes('0.0.0.0/0') ||
    2 * sources.length + 1 > 60
  ) {
    throw new Error(
      'Invalid Cloudflare list or Lightsail firewall limit exceeded',
    );
  }
  return sources;
}

function machine(
  role: 'data' | 'api',
  sshIp: string,
  publish: boolean,
  protect: boolean,
) {
  const id = role === 'data' ? 'Data' : 'Api';
  const server = new aws.lightsail.Instance(
    id,
    {
      name: role === 'api' ? 'vozzify-api-host' : 'vozzify-data',
      availabilityZone: 'sa-east-1a',
      blueprintId: 'ubuntu_24_04',
      bundleId: 'micro_3_1',
      ipAddressType: 'ipv4',
      addOn: {
        type: 'AutoSnapshot',
        status: 'Enabled',
        snapshotTime: role === 'data' ? '06:00' : '07:00',
      },
      tags: { Project: 'vozzify', Role: role },
    },
    { protect },
  );
  const http = role === 'api' && publish ? [80, 443] : [];
  // Removing the old rules after the new set closes shared ports such as SSH.
  new aws.lightsail.InstancePublicPorts(
    `${id}Firewall`,
    {
      instanceName: server.name,
      portInfos: [22, ...http].map((port) => ({
        fromPort: port,
        toPort: port,
        protocol: 'tcp',
        cidrs: port === 22 ? [`${sshIp}/32`] : cloudflareSources(),
        ipv6Cidrs: [],
      })),
    },
    { deleteBeforeReplace: true },
  );
  return server;
}

export function createHosts(sshIp: string, publish: boolean, protect = true) {
  const api = machine('api', sshIp, publish, protect);
  const data = machine('data', sshIp, false, protect);
  const address = new aws.lightsail.StaticIp('ApiAddress', {
    name: 'vozzify-api',
  });
  new aws.lightsail.StaticIpAttachment('ApiAttachment', {
    instanceName: api.name,
    staticIpName: address.name,
  });
  return {
    apiIp: api.privateIpAddress,
    dataIp: data.privateIpAddress,
    apiPublicIp: address.ipAddress,
  };
}
