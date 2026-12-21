# Vozzify on AWS

Run the commands below at the repository root. The SST stack uses the
`production` stage in São Paulo. Live traffic uses `public` with
`webHosting: "lightsail"`. A fresh installation starts in `restore`.
These commands never edit external DNS or Coolify.

## Everyday commands

| Command | Effect |
| --- | --- |
| `nub run aws:up` | Provision in restore mode, wait for SSH, prepare both hosts including log forwarding and check networking and backups. Reuse healthy servers. |
| `nub run aws:deploy` | Release the API and web images published on GHCR by immutable digest. In restore mode only stage the API. |
| `nub run aws:backup` | Create and verify an encrypted PostgreSQL backup in S3. Print the URI. |
| `nub run aws:restore <file-or-S3-URI> --check-only` | Rehearse a restore in a disposable local PostgreSQL 17 container. |
| `nub run aws:restore <file-or-S3-URI>` | Replace production PostgreSQL after staging, confirmation and a rollback backup. Leave writers paused. |
| `nub run aws:down` | After interactive confirmation, archive both data stores and delete the application infrastructure, including both disks and the static IP. |

For `aws:up`, `aws:deploy` or `aws:down`, append `--dry-run` to print an offline description without reading credentials
or changing anything. For a live infrastructure comparison, use `./infra/sst diff`.
Use one operator checkout at a time. Local locking covers these commands and
`./infra/restore`. Changes to the SST resources require an operator deployment.

## Production releases from GitHub

The CI workflow compares each push to `main` with the last release confirmed
by the host. It builds only changed applications, including their shared inputs.
Both images build on the first run. A newer push supersedes a stale run before
publication. Failed or skipped releases remain part of the next comparison.
The Music catalog keeps its separate release pipeline.

Set the Actions repository variables `AWS_DEPLOY_ROLE_ARN` and
`AWS_DEPLOY_BUCKET` from the SST outputs `deliveryRoleArn` and `deliveryBucket`.
The IAM trust policy is pinned to this repository's immutable identity and
main branch. A repository transfer requires a trust policy review. The
publisher can only request releases and read receipts in the delivery bucket.
It authenticates with OIDC and has no shell, backup or database access.

On the existing Lightsail API machine a systemd timer checks S3 every minute.
The operator's public Lightsail deployment installs it. Run
`python3 -B infra/ops/install_delivery.py` to reconcile it separately after
an SST deployment. The receiver uses a dedicated host key stored in SSM.
It accepts only image digests from the two fixed repositories. It shares the
operation lock with maintenance commands and refuses to deploy during restore
review. The production job waits for a receipt matching the commit, run,
attempt and requested digests, then checks the public endpoints.

For a failed deployment inspect `journalctl -u vozzify-delivery.service` and
the API and web log groups. A failed health check during replacement triggers
image rollback. Database migrations are not reversed and must support the
previous API. A failed public check after host confirmation needs investigation.
Before retrying an interrupted deployment, check the running containers and
the last receipt. To retry, rerun the workflow for the current head of main.
For manual recovery, supply both known-good digests to `nub run aws:deploy`.
Coordinate manual deployments with Actions and reconcile the running versions
before resuming automation.

## Production logs

Open [CloudWatch Logs in São Paulo](https://sa-east-1.console.aws.amazon.com/cloudwatch/home?region=sa-east-1#logsV2:log-groups)
and filter by `/vozzify/prod/`. In Log Analytics, select the saved query
`Vozzify/Production/All` or `Vozzify/Production/Errors`. These include the
independent Lambda group `/aws/lambda/vozzify-backup-monitor`. The dashboard
`vozzify-production-logs` charts incoming bytes and events without polling
Logs Insights. For example, follow new API events in a terminal with
`aws logs tail /vozzify/prod/api --follow --region sa-east-1`.

| Group suffix | Source | Retention |
| --- | --- | --- |
| api, web | NestJS including workers, server-side Next.js | 30 days |
| postgres, redis-api, redis-web, sonic | Database, queues, cache, search | 14 days |
| backup | Hourly PostgreSQL backup service | 30 days |
| caddy, system-api, system-data | Proxy diagnostics, Docker, ingress and Tailscale units, collector health | 7 days |

The operator can [install or troubleshoot the collectors](logging/README.md)
independently of the running application. Raw messages stay on the hosts.
Log groups survive `aws:down` with finite retention and deactivated writers.

## On-demand backups and recovery

```sh
nub run aws:backup
# Optional local copy of a new backup. Choose an unused filename.
nub run aws:backup --output "$HOME/Downloads/vozzify.dump"
# Replace the variable with the S3 URI from aws:backup or a trusted local archive.
DUMP="$HOME/Downloads/vozzify.dump"
nub run aws:restore "$DUMP" --check-only
nub run aws:restore "$DUMP"
```

Use a trusted PostgreSQL 17 custom-format dump. The isolated check needs a
local `postgres:17-alpine` Docker image. It does not change AWS. Manual copies
under `manual/` have no automatic expiration. Hourly backups continue every
hour with two-day retention, plus 30 days for the daily copy.

Before replacing a live database, close external connections including
DataGrip and stop external writers. Type `RESTORE vozzify/production` only
after checking the source and destination. The command loads a separate
database, checks the users and tracks tables, stops Caddy, web and API,
closes temporary SQL access and archives PostgreSQL and the queue Redis
to `retained/`. It swaps database names in one transaction, preserves the
old database with connections disabled, and triggers another hourly backup.
Retained objects and previous databases consume storage until removed.

The queue is **not** rolled back with Postgres. Reconcile pending BullMQ
jobs with the restored state and invalidate stale external caches. Then use
`nub run aws:deploy` and confirm `RESUME vozzify/production`. This applies
migrations, rebuilds Sonic, clears only the web Redis and restarts services.
Check API readiness and search. If an operation is interrupted, inspect
the active database and backup status before repeating any restore.
Use `./infra/restore` below only on the first boot of an empty stack.

## Production layout

| Host or service | Restore phase | Production |
| --- | --- | --- |
| API Lightsail, 1 GB RAM, 2 vCPUs, 40 GB disk | Web Redis with a 96 MiB limit, pinned API image | API, embedded workers, FFmpeg, Caddy and Next.js |
| Data Lightsail, same size | PostgreSQL 17, queue Redis 8, Sonic | Rebuild the search index from PostgreSQL |
| S3, EventBridge, Lambda, CloudWatch, SNS | Hourly encrypted dumps and independent monitoring | Check actual dump sizes and duration |

Both machines have 2 GiB swap, daily snapshots and private IPs. Lightsail
allows public SSH from one operator IPv4 only. The API has an attached
static IPv4. Private service ports are filtered before Docker DNAT.
Tailscale is for operator and Metabase access. Traffic between the machines uses Lightsail
private networking. Next.js reaches the API and web cache on the Docker
network. The web container has a 384 MiB memory limit, 640 MiB combined
memory and swap and no host port. Caddy terminates origin TLS for both
domains. Both A records use the Cloudflare proxy. Only Cloudflare can
connect to the public web ports. No NAT gateway is provisioned.

## Metabase reporting

After a fresh restore and migrations, run
`python3 -B infra/ops/metabase.py --client <server-tailscale-ipv4>` from the
operator checkout. The designated online peer must be named `server`.
The data host accepts TCP 5436 only from this Tailscale peer. The separate
temporary DataGrip listener on 5432 keeps its original restrictions.

Edit [Vozzify Production](https://metabase.vozzify.com/admin/databases/2)
in place. Use the data host's Tailscale IPv4, port 5436, database `vozzify`,
user `metabase_reader` and SSM SecureString
`/vozzify/production/MetabaseReaderPassword`. Test the connection and
verify the Overview and Sessions dashboards. The parameter persists across
rebuilds. Review new tables and sensitive fields in `ops/metabase.sql`
before extending grants. The reader's search path masks file locations
for processing queries. Session metrics have only user IDs and timestamps.

Manual restore pauses an active reporting listener before archival and
reapplies read access after a successful swap. An uncertain swap or a grant
failure requires checking the active database before re-enabling reporting.
If the restored schema predates these grants, finish migrations and rerun
the Metabase command. Hourly and manual backups keep reporting online.

## First restore into an empty stack

Use the existing checkout with its ignored local settings, host pins and
SST outputs. Keep an independent copy of the source and use a **trusted**
PostgreSQL 17 custom archive produced with `pg_dump -Fc` for the full
Vozzify database. A plain SQL file or a backup of the Coolify control plane
will be rejected. Keep the archive outside this repository.

1. Check the source database, migration history and counts. Freeze writes
   and reconcile pending BullMQ jobs for the **final** dump. A dump taken
   while the old app stays live will need a separate reconciliation plan.
   Redis jobs, roles, R2 objects and external providers are outside pg_dump.
2. Optionally rehearse locally with an isolated Docker container, then
   restore once to the AWS target.

```sh
python3 -B infra/backup/drill.py /secure/path/vozzify.dump
./infra/restore /secure/path/vozzify.dump
python3 -B infra/ops/verify.py
```

The restore streams over pinned SSH with short-lived Lightsail credentials.
It needs the configured AWS CLI and the operator's allowed public IP. It
does not depend on the PC's VPN. It checks the archive, the users and tracks
tables and the empty destination before a single transaction. It never runs
`--clean`. Compare the reported counts with the source. A successful restore
writes a marker and requests a fresh backup. If backup upload fails after
commit, fix the backup and rerun `verify.py --enable-backups`. Do not repeat
the database restore. The API, workers and public proxy remain off.

For optional SQL access, connect the designated PC to the same tailnet and
run `python3 -B infra/ops/verify.py --enable-access`. The printed data
address accepts port 5432 for six hours or until reboot. Use database and
user `vozzify`. Retrieve the password from the SSM SecureString
`/vozzify/production/PostgresPassword` in a private client. The listener is
limited to the configured PC. Prefer the restore command above since a
manual import bypasses its checks and completion marker.

## Reproduce the restore environment

Use Node from `.node-version`, nub, Python 3.11+, OpenSSH, Docker Compose, Buildx
and an authenticated AWS CLI profile for the intended account. Preserve
the SST state and the SSH host pins securely. The stack protects persistent
resources and uses SSM SecureStrings for generated credentials. A fresh
deployment creates billable resources. Check the plan first.

```sh
nub install --frozen-lockfile
install -d -m 700 infra/.local
# Only for a new checkout. Keep existing settings and host pins.
test -f infra/.local/settings.json || install -m 600 infra/settings.example.json infra/.local/settings.json
```

Fill in the account ID, operator IPv4, email and Tailscale client IPv4.
Keep `mode` set to `restore`. If the operator's public address changes,
update `sshIp`, review the diff and deploy the new /32. Avoid widening SSH.
The first connection pins the AWS host key or, when Lightsail omits it,
trusts the first connection to the new instance IP reported by AWS.
Verify any changed host fingerprint independently.

Run `nub run aws:up` and follow any Tailscale login links for new machines.
This leaves the database ready for a manual restore. On a live
production stack it only verifies the installation. For an optional recovery
exercise before importing, `python3 -B infra/ops/roundtrip.py` uses disposable
databases on the data VM. Confirm the SNS subscription by email for backup
alerts. The account-wide USD 30 monthly budget alerts on actual or forecast
spend before credits. It does not cap costs. The AWS Free account plan can
end before the credits expire. Check the plan deadline before serving users.

The first boot resolves the latest published API image unless a full
`ghcr.io/theryston/vozzify/api@sha256:...` is pinned as `image` in settings.
Deploy resolves the latest published versions unless given `--digest sha256:...`
for the API and `--web-digest sha256:...` for Next.js.
Successful staging saves the selection for subsequent boots. Local API
edits require an image publication through the existing release workflow.

## Production release

1. Use a private mode 0600 file matching the [integration template](hosts/integrations.env.example).
   Preserve the original Better Auth secret and external provider settings.
   Stage them using `nub run aws:deploy --integrations "$FILE"` in restore mode.
   Keep the file backed up outside Git. The operator file used on this
   workstation is `infra/.local/integrations.env`.
2. Use `webHosting: "lightsail"` and set `mode` to `public` after the
   restore and queue handoff. Run `nub run aws:deploy`. Only confirm first
   activation when the previous workers and writers have stopped. Subsequent
   releases use the same command and verify all running services.
3. In Cloudflare keep both `api.vozzify.com` and `vozzify.com` **Proxied**.
   Both A records point to the SST `apiPublicIp`. Keep HTTPS to the origins.
   The Lightsail firewall accepts HTTP and HTTPS only from the published
   [Cloudflare IPv4 ranges](https://www.cloudflare.com/ips-v4). Caddy
   validates each hostname over HTTP and renews the origin certificates.
4. Check `https://api.vozzify.com/v1/health/ready`, search, SSR, static assets,
   image optimization and revalidation. Uploads are subject to the zone's
   request size limit. Check memory during real audio processing.
5. The image workflows publish without restarting old Coolify writers.
   Preserve R2, Music catalog and RunPod. Reconcile all writes and jobs
   before reverting DNS or restarting any previous workers.

### Optional CloudFront migration

AWS requested account verification before creating a distribution.
There is no live CloudFront distribution or web Lambda. The existing
ACM validation CNAME remains DNS-only for renewal. Switching the web to
CloudFront requires a separate cutover after AWS accepts the account.
Prepare peering via `python3 -B infra/ops/peer.py`. Use `webHosting: "cloudfront"`
with an issued us-east-1 ACM ARN as `certificate`. Review the SST diff
before deploying. This option builds from the checkout, uses private
Lambda networking and signs origin requests. Check the published
[IPv6 ranges](https://www.cloudflare.com/ips-v6) too. Keep the existing
site live until the new proxied apex CNAME has been verified, then retire
only the old web container and apex route. Leave the API A record alone.

See [capacity and costs](../docs/research/aws-sao-paulo-hosting.md),
[host details](hosts/README.md) and [backups](backup/README.md).

## Remove and rebuild

Before `nub run aws:down`, stop external writes, preserve the integration
file and remove any live DNS records targeting resources being released.
The new static IP and distribution can differ after a rebuild. The command
requires a terminal and an exact confirmation. It stops Caddy and API
workers, closes the temporary SQL listener, uploads a fresh PostgreSQL dump
and saves the queue Redis RDB. The operator needs read/write permissions
on the backup bucket and local temporary space for the RDB. The command
checks both S3 objects for encryption, size, checksum and no expiration.

After verification, SST removes the web, dedicated subnets and monitoring
and lifts the deletion guard on the two machines. A second deploy deletes
the hosts and static IP and deactivates the backup writer key. Tailscale
logout may leave old device entries in the admin console. The default VPC
and regional Lightsail peering are shared. They remain, along with SST state,
encrypted settings, budget, SNS subscription and the private backup bucket.
S3 storage continues to incur charges. Existing hourly and daily backups
keep their normal lifecycle. The final pair under `retained/` has no expiry.

If interrupted after archival, leave the writers stopped and repeat
`nub run aws:down` from this checkout. It validates the stored instance
identities and both archives before resuming. Do not remove
`infra/.local/shutdown.json` or run a competing deployment.

After completion, `infra/.local/last-shutdown.json` records both keys. Use
`nub run aws:up`, download the selected `postgres.dump` to a private path
and follow the restore procedure above. A dump from an empty installation
contains no application tables. Use the original source backup in that
case. Restore or reconcile the queue separately before activation. Verify
`queue.rdb` on an isolated Redis 8 with a fresh volume and AOF disabled,
then enable AOF and check the rewrite before normal startup. Never replay
jobs automatically. The web cache and Sonic index can be regenerated.
