# Hosting vozzify in São Paulo

Prices checked on 2026-12-21 for `sa-east-1`, in USD before taxes.
The [production deployment](../../infra/README.md) runs on two small
[Lightsail instances in São Paulo][region] behind Cloudflare.
The 2 GB bundle was unavailable to this account at provisioning time.

## Infrastructure as code without Coolify

The [SST stack](../../infra/sst.config.ts) uses [AWS provider resources][providers].
It protects persistent resources and keeps [deployment state][state]
outside the VMs. The operator stages immutable API image digests using
short-lived Lightsail SSH certificates. CI validates infrastructure only.

| Component | Configuration | Monthly base |
| --- | --- | ---: |
| API host | [Lightsail Linux][prices], 1 GB, 2 vCPUs, 40 GB, IPv4. Web Redis capped at 96 MiB. NestJS, workers, FFmpeg and Caddy | $7 |
| Data host | 1 GB, 2 vCPUs, 40 GB, IPv4. PostgreSQL 17, queue Redis 8 and Sonic | $7 |
| Web | Next.js on the API host, 384 MiB container memory limit | Included |
| Backups | 5 GB-month of [S3 Standard][s3], 1,000 PUTs, 9,000 monitor LISTs and 30 GB-month of [snapshots][snapshots] | ~$1.78 |

The two hosts cost $14 monthly. With the backup assumptions the estimate
is $15.78 before logs, other services, overages and taxes. The $30 alert
is not a spending cap. Check the [account plan deadline][plans] separately
from credit expiration. The live site does not need a third VM, NAT
gateway or web Lambda. CloudFront requires account verification.

Both hosts have 2 GiB of swap and no standby. The API's historical peak
including file cache exceeded its new physical memory. Under real traffic,
measure concurrent audio processing, Caddy, cache evictions,
swap activity and hourly dumps. If the account permits it, an upgrade of
the API host to 2 GB would add $5 per month. Do not assume the smaller
host has spare memory before measuring actual load.

### Hourly PostgreSQL backups

SST provisions a private, encrypted S3 bucket in São Paulo, retained
independently of both VMs. The data host runs a non-overlapping systemd timer
every hour, starting with an empty database backup and a new backup
immediately after restore. Use PostgreSQL 17 [pg_dump -Fc][dump] for a
consistent compressed archive. Check the archive, upload it over TLS under
a unique UTC key and verify its checksum before reporting success.
Give the uploader no delete permissions. Alert independently if a run fails
or no verified backup arrives for 75 minutes. Test a [restore][pgrestore]
in an isolated database before cutover and monthly thereafter.

Configured [S3 lifecycle][lifecycle] retention is two days for hourly objects
and 30 days for the midnight UTC dump under a separate daily prefix.
Manual and pre-recovery archives have no automatic expiration.
Measure compressed size and run time after rollout. Failed jobs can leave
gaps longer than one hour. Keep queue persistence and snapshots separate.

### Production network

The API host accepts web requests only from Cloudflare on TCP 80 and 443.
The web container uses Docker service addresses for the API and cache.
Private application traffic between machines stays on Lightsail.
The backup monitor runs independently in Lambda. Traffic to hosted
providers including Music catalog, R2 and RunPod remains external.

### Optional [SST Nextjs with OpenNext][sstnext] after account verification

- Allow HTTPS for the public web, browser and mobile API clients and Stripe.
  Use private service addresses for SSR and storage. Only the API needs
  PostgreSQL, queue Redis and Sonic. The SSR function needs the web Redis.
  Apply host firewall rules compatible with Docker as the [Lightsail firewall][firewall]
  filters public ingress only. If policy requires instances without any
  public address, price EC2 private subnets separately.
- Use [Lightsail peering][peer] with the default VPC in the region. Manage
  [peering status][peerstatus] and [creation][peercreate] idempotently.
  Configure the SSR function with explicit subnets and security groups in
  that VPC. Check routes in both directions. A second unrelated VPC will
  not provide that path.
- Avoid a managed NAT gateway. The [São Paulo EC2 price list][ec2] puts
  one gateway at $0.093/hour ($67.89 for 730 hours) plus $0.093/GB and
  any public IP cost. A [VPC-connected Lambda][lambdavpc] needs an explicit
  outbound design. Use free [gateway endpoints][gateway] for S3 and DynamoDB,
  then test [SQS dual-stack][sqs] and external hosts through [IPv6 egress][egress].
  Keep image optimization outside the VPC if possible. Test remote Open
  Graph images and any IPv4-only dependency. Do not assume internet access
  through Lightsail peering.
- Keep [250 MiB uploads](../../packages/contracts/src/private-tracks.ts) on
  the API. Route authenticated audio and Range requests directly to the
  API or authorized storage after testing the existing fallback. Check
  [Lambda payload limits][quotas] and [Function URL streaming limits][stream].
- Verify Next.js 16.3.4 with Cache Components, partial prerendering,
  locale and legacy redirects, authentication, image processing and WASM.
  [OpenNext's incremental cache][incremental] uses S3, DynamoDB and SQS.
  The [two web cache handlers](../../apps/web/next.config.ts) have a
  different role. Verify the [Redis handler](../../apps/web/cache-handlers/redis.ts)
  finds its build ID and [tag invalidation](../../apps/web/app/api/revalidate/route.ts)
  reaches separate warm and cold instances. Never share personalized HTML.

### Optional Lambda cost sensitivity

Coolify Analytics reported about 1.51 million web requests, 16.73 GB and
280,270 image optimizer requests in the 30-day view on 2026-12-21.
Images accounted for about 3,370 of the 3,380 web 5xx responses. Include
their cache hit rate, origin errors and optimizer duration in the pilot.
The request count includes static responses. It is not an invocation count.
CloudFront cache hits can avoid compute while revalidation can add work.

Illustrative ARM64 Lambda costs for 1.51 million invocations at 1 GB using
the unused [monthly allowance][lambda] and [regional rates][lambdaregion].
The durations are example means including billed setup time. The measured
HTTP 95th percentile is not a Lambda mean.

| Mean billed duration | GB-seconds | Lambda with allowance | Lambda without allowance | Total with allowance and $15.78 base |
| ---: | ---: | ---: | ---: | ---: |
| 250 ms | 377,500 | $0.10 | $5.34 | $15.88 |
| 500 ms | 755,000 | $4.84 | $10.37 | $20.62 |
| 1 s | 1,510,000 | $14.90 | $20.44 | $30.68 |

Check Cloudflare proxy limits, [CloudFront usage][cdn], Lambda@Edge signing, image processing, S3 and DynamoDB requests,
queue traffic, logs, network charges and taxes separately. The backup
budget depends on actual stored bytes and request counts. SSR uses a
buffered Lambda URL due to [VPC streaming limitations][stream].

Before switching DNS, rehearse restore of PostgreSQL and durable queue data
from encrypted external backups, rebuild Sonic, warm the web cache, restore
secrets securely and verify the external integrations. Stop old writers and
workers before copying final state. Keep an isolated rollback copy, including
the old control plane and stopped legacy resources. Reconcile any new writes
before reverting traffic. No Coolify restore is needed in the new design.

## Credit and account lifetime

Check [Billing → Credits][balance] for the remaining balance, eligible
services and expiry before cutover. Model each credit only up to the eligible
charges it can pay before expiry. [Promotional credits][credits] generally exclude upfront
reservation fees, domain registration and transaction taxes.

Use the expiration date shown for each [AWS Free Tier credit][terms] in
Billing. The free account plan closes at six months
or when the balance runs out, whichever happens first. [Upgrade to the paid
plan][plans] before either limit to keep production online and retain eligible
unexpired credit. Set alerts for gross usage and the remaining credit.

[Eligible activities][activities] such as creating a cost budget can earn
$20 each, up to another $100 [within the first six months][free-faq].
Some activities incur charges. Check eligibility before budgeting for them.
[Lightsail replaced its old trial offers][billing] with the AWS Free Tier.

## Moving to a larger Lightsail plan

1. Stop writes, drain workers, back up the database and stop stateful services.
2. [Restore a snapshot on a larger instance][upsize] in São Paulo.
3. [Reapply custom firewall rules][restore] and verify volumes, database
   integrity, API readiness and web access before moving the static IPv4.
   Update DNS if the IPv6 address changes. Start workers only on the new host.
4. Reconcile new writes before rollback. After acceptance, retire the old
   VM because [stopped Lightsail instances still incur charges][billing].

[region]: https://aws.amazon.com/about-aws/whats-new/2026/06/amazon-lightsail-aws-regions/
[dump]: https://www.postgresql.org/docs/17/app-pgdump.html
[pgrestore]: https://www.postgresql.org/docs/17/app-pgrestore.html
[lifecycle]: https://docs.aws.amazon.com/AmazonS3/latest/userguide/lifecycle-expire-general-considerations.html
[providers]: https://sst.dev/docs/providers/
[state]: https://sst.dev/docs/state/
[sstnext]: https://sst.dev/docs/component/aws/nextjs/
[firewall]: https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-firewall-and-port-mappings-in-amazon-lightsail.html
[peer]: https://docs.aws.amazon.com/lightsail/latest/userguide/lightsail-how-to-set-up-vpc-peering-with-aws-resources.html
[peerstatus]: https://docs.aws.amazon.com/lightsail/2016-11-28/api-reference/API_IsVpcPeered.html
[peercreate]: https://docs.aws.amazon.com/lightsail/2016-11-28/api-reference/API_PeerVpc.html
[lambdavpc]: https://docs.aws.amazon.com/lambda/latest/dg/configuration-vpc.html
[gateway]: https://docs.aws.amazon.com/vpc/latest/privatelink/gateway-endpoints.html
[sqs]: https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dual-stack.html
[egress]: https://docs.aws.amazon.com/vpc/latest/userguide/egress-only-internet-gateway.html
[quotas]: https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html
[stream]: https://docs.aws.amazon.com/lambda/latest/dg/configuration-response-streaming.html
[incremental]: https://opennext.js.org/aws/inner_workings/components/server/node
[lambda]: https://aws.amazon.com/lambda/pricing/
[lambdaregion]: https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AWSLambda/current/sa-east-1/index.csv
[cdn]: https://aws.amazon.com/cloudfront/faqs/
[s3]: https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonS3/current/sa-east-1/index.csv
[prices]: https://aws.amazon.com/lightsail/pricing/
[billing]: https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-frequently-asked-questions-faq-billing-and-account-management.html
[snapshots]: https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-faq-snapshots.html
[balance]: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/credits-view-balance.html
[credits]: https://aws.amazon.com/awscredits/
[terms]: https://aws.amazon.com/free/terms/
[plans]: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html
[activities]: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans-activities.html
[free-faq]: https://aws.amazon.com/free/free-tier-faqs/
[ec2]: https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/sa-east-1/index.csv
[upsize]: https://docs.aws.amazon.com/lightsail/latest/userguide/how-to-create-larger-instance-from-snapshot-using-console.html
[restore]: https://docs.aws.amazon.com/lightsail/latest/userguide/lightsail-how-to-create-instance-from-snapshot.html
