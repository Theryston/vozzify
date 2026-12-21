# PostgreSQL backups

Copy this directory to `/opt/vozzify/backup` on the data VM. Run the host
commands as root. The service expects Python 3, AWS CLI v2 and the PostgreSQL
17 Compose service in `/opt/vozzify/data.yaml` with `/opt/vozzify/.env`.
Keep `/etc/vozzify/backup.env` owned by root with mode 0600. It supplies
`BACKUP_BUCKET`, `AWS_DEFAULT_REGION=sa-east-1`, `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY`. The writer needs only `s3:PutObject` with AES256
encryption for `hourly/*.dump` and `daily/*.dump`.

For routine production operations use [the operator commands](../README.md#on-demand-backups-and-recovery).
`nub run aws:backup` saves a verified manual copy. `nub run aws:restore`
keeps the timer active and coordinates the swap with the publisher lock.

## Initial verification and restore

1. Provisioning calls `cd /opt/vozzify/backup && bash install.sh`. First
   installation leaves the timer disabled. Reinstallation preserves the
   existing schedule.
2. Run `python3 -B infra/ops/verify.py --enable-backups` from the checkout
   before restoring to exercise S3 with the empty database. The restore
   script requests another backup after commit. For a manual restore, run
   `cd /opt/vozzify/backup && bash enable-backups.sh` after verifying the
   restored database. Activation uploads immediately and enables the timer
   only on success. Keep application writes paused during verification.
3. For a local check, create a **new** private archive with
   `python3 -B backup.py snapshot /root/initial.dump`. This runs the same
   dump and validation steps as the timer without contacting S3. Transfer it
   securely to an isolated machine with enough disk for the full database
   and its WAL. Run `python3 -B drill.py /secure/path/initial.dump` from this
   directory. Compare the user and track counts with the source at cutover.
   Remove both temporary archives after verification.
4. On the VM check `systemctl list-timers vozzify-backup.timer`
   and `journalctl -u vozzify-backup.service -n 20`. Note the hourly object key.
5. On the isolated machine use a separate operator profile with
   `s3:GetObject` on the selected key and a current AWS CLI. Run
   `AWS_PROFILE=restore python3 -B drill.py --s3 "$BUCKET" "$KEY"`.
   This compares SHA-256 against S3 before restoring. Repeat periodically
   and before migrations. Keep read access off the data VM.

The drill requires a local `postgres:17-alpine` image. It creates a fresh
network-isolated container with an anonymous volume, restores in a single
transaction without ownership or grants, checks both tables and removes the
container and volume. Use trusted archives only. A PostgreSQL database dump
excludes cluster roles, Redis jobs, object storage, Sonic and host secrets.

## Operations

Every UTC hour the job runs `pg_dump -Fc`, reads all data through
`pg_restore`, and sends the compressed archive with S3-validated SHA-256.
The midnight run writes the daily copy before the hourly copy. S3 lifecycle
rules expire hourly copies after two days and daily copies after 30 days.
The host needs free disk for the compressed archive. Move to multipart
backups before it reaches the 5 GB single-upload ceiling or takes 45 minutes.
Systemd and a file lock prevent concurrent publishers.

The external monitor checks S3 every five minutes. It fails if no nonempty
hourly dump was written in the last 75 minutes or if listing fails. A separate
alarm checks for missing Lambda invocations. Confirm the SNS subscription
to receive alarm and recovery notices. Alarm evaluation adds delivery latency.
Check the timer, disk space, PostgreSQL health and credentials after a failure,
then run `systemctl start vozzify-backup.service` to retry.
Only for an out-of-band recovery without the operator commands, run `systemctl disable --now vozzify-backup.timer`
and wait for any active backup to finish.

## Local tests

From this directory, run `python3 -B -m unittest discover -s tests`,
`python3 -B -m unittest discover -s ../monitor` and
`node --test ../monitor/monitor.test.mjs`. Run
`bash tests/roundtrip.sh` to exercise the real dump and isolated restore
using a synthetic database and a truncated archive. Tests require no AWS
access and never pull Docker images.
