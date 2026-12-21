# Hosting vozzify in São Paulo

Prices checked on 2026-12-21 for `sa-east-1`, in USD before taxes.
The [restore deployment](../../infra/README.md) uses two small hosts,
[Lightsail in São Paulo][region] and a separate web deployment phase.
The 2 GB bundle was unavailable to this account at provisioning time.
The comparison sections below retain the original alternatives.

## Infrastructure as code without Coolify

The [SST stack](../../infra/sst.config.ts) uses [AWS provider resources][providers].
It protects persistent resources and keeps [deployment state][state]
outside the VMs. The operator stages immutable API image digests using
short-lived Lightsail SSH certificates. CI validates infrastructure only.

| Component | Configuration | Monthly base |
| --- | --- | ---: |
| API host | [Lightsail Linux][prices], 1 GB, 2 vCPUs, 40 GB, IPv4. Web Redis capped at 96 MiB. NestJS, workers, FFmpeg and Caddy after activation | $7 |
| Data host | 1 GB, 2 vCPUs, 40 GB, IPv4. PostgreSQL 17, queue Redis 8 and Sonic | $7 |
| Web after restore | [SST Nextjs with OpenNext][sstnext], ARM64 Lambda, S3, global CloudFront | Metered |
| Backups | 5 GB-month of [S3 Standard][s3], 1,000 PUTs, 9,000 monitor LISTs and 30 GB-month of [snapshots][snapshots] | ~$1.78 |

Estimated base is $15.78 including the backup assumptions. At the 500 ms
illustrative load below, allow about $21–23 monthly including a small
allowance for logs, requests and ancillary services. This is a planning
estimate. Heavy SSR or image work can exceed the $30 alert.
At $21 a month, $100 covers about 4.8 months and $120 covers 5.7 months
before taxes if eligible, unexpired and otherwise unused. Check the
[account plan deadline][plans] separately from credit expiration.

Both hosts have 2 GiB of swap and no standby. The API's historical peak
including file cache exceeded its new physical memory. Before public
traffic, measure concurrent audio processing, Caddy, cache evictions,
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
Measure compressed size and run time after rollout. Failed jobs can leave
gaps longer than one hour. Keep queue persistence and snapshots separate.

### Network and cost boundaries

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

### Web cost sensitivity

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

Check [CloudFront usage][cdn], image processing, S3 and DynamoDB requests,
queue traffic, logs, network charges and taxes separately. The backup
budget depends on actual stored bytes and request counts. SSR uses a
buffered Lambda URL due to [VPC streaming limitations][stream].

Before switching DNS, rehearse restore of PostgreSQL and durable queue data
from encrypted external backups, rebuild Sonic, warm the web cache, restore
secrets securely and verify the external integrations. Stop old writers and
workers before copying final state. Keep an isolated rollback copy, including
the old control plane and stopped legacy resources. Reconcile any new writes
before reverting traffic. No Coolify restore is needed in the new design.

## Source inventory

The Coolify server inventory on 2026-12-21 showed one x86-64 host, three
running services in production and two stopped legacy resources.

- API, one-shot migrations, PostgreSQL 17 and a dedicated Redis 8 for
  [BullMQ workers and scheduled jobs](../../apps/api/CLAUDE.md#jobs-queues-and-cache-redis).
- Next.js and a second Redis 8 for the [web cache](../../apps/web/CLAUDE.md#rendering-data-fetching-and-cache).
- [Sonic](../track-search-sonic.md#production-placement) with persistent storage.
  Its status showed running without a health result. Test a known search.
- Archive Coolify configuration and inventory the routing services.
  Confirm what depends on the additional running Nginx proxy before cutover.
  Preserve the stopped Notefinder web app and database as stopped resources.
  Identify and copy the unmounted 140 MiB PostgreSQL volume separately.
  Its size and name alone do not establish ownership.

The [Music catalog](../track-search-sonic.md#production-placement),
[RunPod worker](../../apps/note-detector/CLAUDE.md) and
[Cloudflare R2 and asset Worker](../operations/public-assets.md) run outside
this Coolify host. Keep those integrations and existing costs separate.
Local MinIO and the catalog's Meilisearch are outside this migration.

## Measured load

The host had two CPU cores, 3,814 MiB RAM, 801 MiB available, no swap and
16 GiB used on a 38 GiB root filesystem. Docker reported 6.76 GB of images,
2.42 GB of container layers and 796 MB in seven volumes. Those numbers
overlap with filesystem usage. The production data volumes measured roughly
233 MiB for PostgreSQL, 90 MiB for the API Redis, 215 MiB for web Redis and
3.3 MiB for Sonic. Preserve bind mounts and configuration separately.

Approximate values from 917 rendered points per [Sentinel chart][metrics]
over the week ending 2026-12-21. Each point represents an interval of
about 11 minutes. Brief peaks can be higher. The 24-hour chart independently
showed 22.3% average CPU and 2.90 GiB average memory.

| Total host metric | Mean | 95th percentile | Highest plotted point |
| --- | ---: | ---: | ---: |
| CPU | 22.2% | 26.6% | 33.6% |
| Memory | 77.7% | 79.4% | 80.7% |
| Root disk | 38.9% | 41.5% | 41.8% |
| Receive | 12.4 KB/s | 19.9 KB/s | 434.5 KB/s |
| Transmit | 19.5 KB/s | 48.9 KB/s | 189.2 KB/s |

The interface counters showed about 82 GB received and 106 GB sent over
roughly 75 days of uptime. A 30-day projection from those counters is 75 GB
combined. The weekly chart suggests around 85 GB. Neither estimate measures
AWS billing directly. Even 85 GB is under 5% of the 4 GB plan's allowance.

| Component | Docker memory sample | Peak including file cache |
| --- | ---: | ---: |
| Web | 670 MiB | 905 MiB |
| API | 482 MiB | 1,137 MiB |
| PostgreSQL | 158 MiB | 214 MiB |
| Web Redis | 258 MiB | 382 MiB |
| API Redis | 111 MiB | 156 MiB |
| Sonic | 10 MiB | 34 MiB |
| Coolify application alone | 492 MiB | 856 MiB |

The peaks come from individual cgroup counters since each container started.
Their timing differs, so adding them would overstate simultaneous usage.
The running containers reported zero OOM kills in those counters.
The [MP3 worker](../../apps/api/src/modules/tracks/track-mp3.processor.ts)
can process two jobs concurrently and the [conversion path](../../apps/api/src/modules/tracks/track-mp3.service.ts)
loads a WAV into memory. Include audio work when testing headroom.

## Comparison if retaining Coolify

| Layout | Compute per month | With backups per month | Months on $120 | First year after $100 | First year after $120 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 4 GB pilot, all services | $24 | $25.21 | 4.8 | $202.51 | $182.51 |
| 4 GB application + 2 GB Coolify | $36 | $37.71 | 3.2 | $352.51 | $332.51 |
| 8 GB, all services | $44 | $45.21 | 2.7 | $442.51 | $422.51 |

These scenarios assume a full year at one size and exclusive use of eligible
credits. Allow 20 GB-month of billed snapshots for a single host or 30 GB-month
across two, plus 5 GB-month of [S3 Standard in São Paulo][s3] at $0.0405/GB
and 1,000 PUT requests at $0.007 total. Annual totals use unrounded inputs.
Snapshot churn, retention and dump sizes determine the actual bill. The
extra-credit example assumes one $20 activity on top of the initial $100.

Coolify and its stores used about 540 MiB and averaged 7.5% of both cores
over 36 hours. Test the new hosts with a backup and concurrent audio jobs.

Over 48–72 hours of representative traffic, check [burst capacity][burst],
request latency, available memory, queue backlog and OOM events.

## Cost of one always-on server

The [general-purpose Linux bundles][prices] include SSD storage and public
IPv4 and IPv6 connectivity. [An attached static IPv4 address][billing] costs
nothing extra. These are monthly plan caps for continuous use. The last two
columns assume a single $100 credit, fully available for this workload.

| RAM | vCPUs | SSD | Transfer/month in São Paulo | Monthly | Months covered | Year 1 after credit |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 GB | 2 | 40 GB | 1 TB | $7 | 12 | $0 |
| 2 GB | 2 | 60 GB | 1.5 TB | $12 | 8.3 | $44 |
| 4 GB | 2 | 80 GB | 2 TB | $24 | 4.2 | $188 |
| 8 GB | 2 | 160 GB | 2.5 TB | $44 | 2.3 | $428 |
| 16 GB | 4 | 320 GB | 3 TB | $84 | 1.2 | $908 |

The $100 credit allows $8.33 per month over a year. The table excludes
backups, external services, domains, migration overlap and overages.

- **CPU.** Lightsail's [sustainable CPU baseline][cpu] is 10% per vCPU for
  1 GB, 20% for 2 and 4 GB, 30% for 8 GB and 40% for 16 GB. The console
  averages across vCPUs. The 4 GB plan can sustain roughly 0.4 vCPU in total
  and handle brief bursts using accrued capacity. Check the burst balance
  during busy periods and deploy prebuilt images to avoid compiling on the VM.
- **Transfer.** [São Paulo receives half the advertised global allowance][transfer].
  The table already applies this adjustment. Both directions consume the
  allowance. Chargeable outbound traffic beyond it costs $0.15/GB, so an
  extra 100 GB of internet egress adds $15.
- **Storage.** [Additional block storage][prices] costs $0.10 per allocated
  GB-month. If only disk space runs short, adding 40 GB costs $4/month.
  [Daily snapshots][snapshots] keep the latest seven copies. AWS charges
  [$0.05 per GB-month of snapshot data][billing], with incremental charges
  for changed blocks. For example, 20 GB of billed snapshot storage across
  all copies adds $1/month. Keep independent database backups off the VM
  and test restores separately.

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

## Alternatives

For EC2, the [regional price list][ec2] gives the Linux shared-tenancy rates
below. Monthly totals include 730 hours, a single-AZ [gp3 volume][ebs] at
$0.152/GB-month with baseline performance and [one public IPv4 address][ip]
at $0.005/hour. The reserved rates assume a one-year Standard Reserved
Instance with no upfront payment. Both columns exclude snapshots, traffic
and surplus CPU charges.

| Instance | RAM / disk | On-demand / hour | Reserved / hour | On-demand / month | Reserved / month |
| --- | --- | ---: | ---: | ---: | ---: |
| t3a.medium (x86) | 4 GiB / 80 GB | $0.0605 | $0.0347 | $59.98 | $41.14 |
| t4g.medium (Arm) | 4 GiB / 80 GB | $0.0536 | $0.0308 | $54.94 | $38.29 |
| t3a.large (x86) | 8 GiB / 160 GB | $0.1210 | $0.0695 | $116.30 | $78.71 |
| t4g.large (Arm) | 8 GiB / 160 GB | $0.1072 | $0.0616 | $106.23 | $72.94 |

Even the reserved Arm configurations exceed the corresponding Lightsail
price. The [API](../../.github/workflows/api-image.yml) and
[web](../../.github/workflows/web-image.yml) publish only `linux/amd64`
today. Arm requires new builds and validation. The [t4g.small
trial][t4g] covers up to 750 aggregate instance hours per month across
eligible regions through 2026-12-31 UTC. It cannot fund a year of operation.
[Spot interruptions][spot] make Spot unsuitable for the only database host.

[IPv6-only Lightsail][prices] reduces the monthly price to $20 for 4 GB
or $40 for 8 GB. It [cannot send or receive public IPv4 traffic][ipv6].
Check client access, image pulls, outbound integrations and webhooks before
considering the $4 saving. A dual-stack VM avoids this dependency.

## Rollback preparation

A [Coolify backup][backup] and [restore][recover] require separate storage
of the encryption key and SSH material. Back up application state separately.
Keep the former host isolated until validation completes. Do not let both
environments send notifications or process the same queue. Keep the domain
names, replace the deployment hooks and validate [API readiness](../api-image.md),
sign-in, search, audio and external integrations. Consider WAL archiving
if recovery to a point between hourly dumps becomes necessary.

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
[bundles]: https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-bundles.html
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
[metrics]: https://coolify.io/docs/core/observability/monitoring/metrics
[burst]: https://docs.aws.amazon.com/lightsail/latest/userguide/monitoring-cpu-burst-capacity.html
[backup]: https://coolify.io/docs/core/backup-and-recovery/instance-backup
[recover]: https://coolify.io/docs/core/backup-and-recovery/instance-restore
[s3]: https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonS3/current/sa-east-1/index.csv
[prices]: https://aws.amazon.com/lightsail/pricing/
[billing]: https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-frequently-asked-questions-faq-billing-and-account-management.html
[cpu]: https://docs.aws.amazon.com/lightsail/latest/userguide/baseline-cpu-performance.html
[transfer]: https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-faq-data-transfer-allowance.html
[snapshots]: https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-faq-snapshots.html
[balance]: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/credits-view-balance.html
[credits]: https://aws.amazon.com/awscredits/
[terms]: https://aws.amazon.com/free/terms/
[plans]: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html
[activities]: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans-activities.html
[free-faq]: https://aws.amazon.com/free/free-tier-faqs/
[ec2]: https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/sa-east-1/index.csv
[ebs]: https://aws.amazon.com/ebs/pricing/
[ip]: https://aws.amazon.com/vpc/pricing/
[t4g]: https://aws.amazon.com/ec2/faqs/
[spot]: https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/spot-instance-termination-notices.html
[ipv6]: https://docs.aws.amazon.com/lightsail/latest/userguide/migrate-to-ipv6-only-plan.html
[upsize]: https://docs.aws.amazon.com/lightsail/latest/userguide/how-to-create-larger-instance-from-snapshot-using-console.html
[restore]: https://docs.aws.amazon.com/lightsail/latest/userguide/lightsail-how-to-create-instance-from-snapshot.html
