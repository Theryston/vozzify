# Production log delivery

SST owns Standard groups, streams, two restricted writers, encrypted SSM
parameters, queries, dashboard, alarm filters and notifications. Each writer
can append only to five named streams. The backup writer remains separate.
Fresh `aws:up` and public `aws:deploy` reconcile both collectors. Live
`aws:up` remains read-only. For a collector-only update after an SST deployment,
run these from the repository root, one machine at a time.

```sh
python3 -B infra/ops/log_hosts.py data
python3 -B infra/ops/log_hosts.py api
```

The installer checks the deployment account, the SSH pin and the machine
role. It tests the pinned Fluent Bit configuration without a network before
replacing collector files. Only the separate logging project and the
source service may restart. Each host receives its own credential file
through SSH. The unprivileged Fluent Bit container can read the filtered
feed and its own credentials. It has no Docker socket or application mounts.

For the first adoption on an already public stack without installed
collectors, review `VOZZIFY_PREPARE_LOGS=1 ./infra/sst diff` and use the same
flag with `./infra/sst deploy` to defer silence alarms. Confirm the initial
system heartbeats and AWS/Logs IncomingLogEvents for both hosts, then review
and deploy the normal stack without that flag. Never use the flag on routine
deployments, since it removes the two silence alarms.

## Delivery and limits

The host source reads the seven existing Docker log streams in total and
selected systemd units every 15 seconds. The first read covers one minute
and subsequent reads recover up to five minutes from the persisted cursor.
Only allowlisted diagnostics, levels, status and safe context leave a host.
Unrecognized errors can appear as `Details withheld`. Investigate raw
messages locally using `docker logs` or `journalctl`. Browser errors, full
SQL statements, HTTP request logs and AWS audit events are outside scope.

Delivery is best effort. Each host budgets 1,250,000 bytes per UTC hour,
including a 128-byte margin per event and room for health signals. That is
at most 1.86 GB for two hosts over 31 days before retries. A saturated poll
(300 lines per source) or hourly cap records `quota_exceeded` once that hour
and triggers the shared email alarm. Bursts can lose events. Two feed files
of at most 4 MB each, a persistent tail offset, a 2 MB input buffer and one
output retry bound storage and retries. A signal in each system group every
hour supports an alarm for two hours of silence. Other account workloads,
retries, storage, query scans and Live Tail count separately toward the
[CloudWatch allowances](https://aws.amazon.com/cloudwatch/pricing/).

## Check or pause a host

On the target host as root, use the following checks. Never print the AWS
credential file or send raw application logs to third parties.

```sh
systemctl status vozzify-log-source.service --no-pager
cat /var/lib/vozzify-log-source/cursor.json
cd /opt/vozzify-logs
docker compose ps
docker compose logs --tail 20 fluent-bit
```

In an emergency stop only log collection on that host with
`systemctl disable --now vozzify-log-source.service` and
`docker compose -p vozzify-logs -f /opt/vozzify-logs/compose.yaml stop fluent-bit`.
Reconcile that host to resume. The existing Docker logging driver and
PostgreSQL backup timer operate independently of these processes.
