import { readFileSync } from 'node:fs';

export function subnetBlock(amazonBlock: string, index: number) {
  const net = amazonBlock.split(':').slice(0, 4);
  const value = Number.parseInt(net[3] || '0', 16);
  if (
    !amazonBlock.endsWith('/56') ||
    (value & 255) !== 0 ||
    ![1, 2].includes(index)
  ) {
    throw new Error('Unexpected Amazon IPv6 block or subnet index');
  }
  net[3] = (value + index).toString(16);
  return `${net.join(':')}::/64`;
}

function privateRouting(
  vpcId: $util.Output<string>,
  peer: string,
  apiIp: $util.Output<string>,
) {
  const gateway = new aws.ec2.EgressOnlyInternetGateway('WebOutbound', {
    vpcId,
  });
  const table = new aws.ec2.RouteTable('WebRoutes', { vpcId });
  new aws.ec2.Route('WebEgress', {
    routeTableId: table.id,
    destinationIpv6CidrBlock: '::/0',
    egressOnlyGatewayId: gateway.id,
  });
  new aws.ec2.Route('WebPrivateApi', {
    routeTableId: table.id,
    destinationCidrBlock: $interpolate`${apiIp}/32`,
    vpcPeeringConnectionId: peer,
  });
  for (const service of ['s3', 'dynamodb']) {
    new aws.ec2.VpcEndpoint(`WebGateway${service}`, {
      vpcId,
      serviceName: `com.amazonaws.sa-east-1.${service}`,
      routeTableIds: [table.id],
      vpcEndpointType: 'Gateway',
    });
  }
  return table;
}

function webGroup(vpcId: string, apiIp: $util.Output<string>) {
  return new aws.ec2.SecurityGroup('WebOnly', {
    vpcId,
    ingress: [],
    egress: [
      ...[3333, 6380].map((port) => ({
        protocol: 'tcp',
        fromPort: port,
        toPort: port,
        cidrBlocks: [$interpolate`${apiIp}/32`],
      })),
      // IPv4 has no default route. Only the VPC gateway endpoints use it.
      {
        protocol: 'tcp',
        fromPort: 443,
        toPort: 443,
        cidrBlocks: ['0.0.0.0/0'],
        ipv6CidrBlocks: ['::/0'],
      },
    ],
  });
}

export function createNetwork(apiIp: $util.Output<string>) {
  const { vpc, peer } = JSON.parse(readFileSync('.local/network.json', 'utf8'));
  if (!/^vpc-[0-9a-f]+$/.test(vpc) || !/^pcx-[0-9a-f]+$/.test(peer)) {
    throw new Error('Run ops/peer.py before provisioning web');
  }
  const block = new aws.ec2.VpcIpv6CidrBlockAssociation('WebIpv6', {
    vpcId: vpc,
    assignGeneratedIpv6CidrBlock: true,
  });
  const table = privateRouting(block.vpcId, peer, apiIp);
  const subnets = ['a', 'b'].map((zone, index) => {
    // The stack retains data by default. Keeping these subnets would block
    // removal of the IPv6 block and reuse of the CIDRs on the next boot.
    const subnet = new aws.ec2.Subnet(
      `WebSubnet${zone}`,
      {
        vpcId: vpc,
        availabilityZone: `sa-east-1${zone}`,
        cidrBlock: `172.31.${240 + index}.0/24`,
        ipv6CidrBlock: block.ipv6CidrBlock.apply((cidr) =>
          subnetBlock(cidr, index + 1),
        ),
        mapPublicIpOnLaunch: false,
      },
      { retainOnDelete: false },
    );
    new aws.ec2.RouteTableAssociation(`WebRoute${zone}`, {
      routeTableId: table.id,
      subnetId: subnet.id,
    });
    return subnet.id;
  });
  return { subnets, securityGroups: [webGroup(vpc, apiIp).id] };
}
