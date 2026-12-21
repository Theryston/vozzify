# Vozzify on AWS

Run the commands below at the repository root. The SST stack uses the
`production` stage in São Paulo. CloudFront is global. The default mode is
`restore`. This workflow never edits external DNS or Coolify.

| Host or service | Restore phase | Later |
| --- | --- | --- |
| API Lightsail, 1 GB RAM, 2 vCPUs, 40 GB disk | Web Redis with a 96 MiB limit, pinned API image | API, embedded workers, FFmpeg and Caddy |
| Data Lightsail, same size | PostgreSQL 17, queue Redis 8, Sonic | Rebuild the search index from PostgreSQL |
| S3, EventBridge, Lambda, CloudWatch, SNS | Hourly encrypted dumps and independent monitoring | Check actual dump sizes and duration |
| SST Nextjs | Build and diff only | OpenNext on regional ARM64 Lambda, S3 and CloudFront |

Both machines have 2 GiB swap, daily snapshots and private IPs. Lightsail
allows public SSH from one operator IPv4 only. The API has an attached
static IPv4. Private service ports are filtered before Docker DNAT.
Tailscale is for operator access. Traffic between the machines uses Lightsail
private networking. The web server uses default VPC peering, two dual-stack
subnets, S3 and DynamoDB gateway endpoints and IPv6 egress. There is no
managed NAT gateway. Confirm IPv6 support on outbound SSR dependencies.

## Restore the application database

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

Use Node from `.node-version`, nub, Python 3.11+, OpenSSH, Docker Compose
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

```sh
./infra/sst install
./infra/sst diff
./infra/sst deploy
python3 -B infra/ops/provision.py
python3 -B infra/ops/peer.py
python3 -B infra/ops/tailnet.py api
python3 -B infra/ops/tailnet.py data
python3 -B infra/ops/verify.py --enable-backups
python3 -B infra/ops/roundtrip.py
```

Wait for the new instances to be running before provisioning. Enroll both
servers through the Tailscale login links. The round trip uses disposable
databases on the data VM. Confirm the SNS subscription by email for backup
alerts. The account-wide USD 30 monthly budget alerts on actual or forecast
spend before credits. It does not cap costs. The AWS Free account plan can
end before the credits expire. Check the plan deadline before serving users.

Use the approved API digest from the release. Keep the full pinned image
reference in the optional `image` field of the local settings to preserve
the selection on a repeat bootstrap.

```sh
python3 -B infra/ops/release.py stage --digest "$DIGEST"
```

While still in restore mode, set `previewDiff` to true temporarily to include
the web in `./infra/sst diff`. This builds the app and exercises the packaged
handler offline. It never enables web deployment in restore mode. Set it
back to false afterwards. The GitHub workflow only validates infrastructure.

## Subsequent activation and cutover

These steps are separate from the restore. Keep the old host available for
rollback. Review [capacity and costs](../docs/research/aws-sao-paulo-hosting.md),
[host details](hosts/README.md) and [backup procedures](backup/README.md).

1. Transfer real integration settings over a secure channel into a mode
   0600 file outside the repository. Follow [the template](hosts/integrations.env.example).
   Keep the existing Better Auth secret, provider credentials and private
   bucket. Omit unused optional keys. Do not paste values into shell arguments.
   Run `python3 -B infra/ops/release.py stage --digest "$DIGEST" --integrations "$FILE"`.
2. After checking source writes, pending jobs, the final restore and its
   backup, set `mode` to `preview`. Run
   `python3 -B infra/ops/release.py activate --old-writers-stopped` only
   when it is safe to process real jobs. This applies migrations, indexes
   Sonic, starts API workers and checks private readiness.
3. Review `./infra/sst diff` and run `./infra/sst deploy` for a public
   CloudFront preview URL. It has no custom DNS. Browser calls still target
   the production API hostname. Test with controlled traffic. Check SSR,
   cookies, revalidation, Redis, images, IPv6, redirects, health, queue
   latency and concurrent FFmpeg jobs. Buffered SSR responses must fit the
   Lambda payload limit. Keep media uploads and audio delivery off Lambda.
   Avoid concurrent writers and assess whether the API needs 2 GB.
4. Only on a separately agreed cutover, supply a validated us-east-1 ACM
   certificate ARN as `certificate`, set `mode` to `public`, then review
   and deploy. This adds the apex to CloudFront and permits API ports 80
   and 443. Coordinate API DNS with `python3 -B infra/ops/release.py public`
   for Caddy TLS, then web DNS. Test authentication, search and playback.
   Reconcile writes before any rollback. Never start both sets of workers.
5. Subsequent API releases use `stage` then `release`. Keep external
   integrations, R2, Music catalog and RunPod in place. Preserve old
   resources until the cutover and backups have been verified.
