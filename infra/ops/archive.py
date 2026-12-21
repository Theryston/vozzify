"""Quiesce writers and retain both stores before an explicitly confirmed teardown."""

import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import re
import shlex
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from cloud import aws, connection, remote


@contextmanager
def locked(role):
    # Hold the same host lock as restore and release through the operator's
    # S3 calls. Disconnecting closes stdin and releases the lock automatically.
    with connection(role) as ssh:
        guard = f"source /opt/vozzify/lib.sh\ninitialize {role}\necho locked\ncat >/dev/null"
        command = "sudo -n bash -euo pipefail -c " + shlex.quote(guard)
        with subprocess.Popen([*ssh, command], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            if proc.stdout.readline() != b"locked\n":
                raise SystemExit(f"Could not lock {role} for archival")
            yield ssh
            if proc.poll() is not None:
                raise SystemExit(f"Lost {role} operation lock")
        if proc.returncode:
            raise SystemExit(f"Failed to complete {role} operation")


def api_compose(ssh, operation):
    cmd = "source /opt/vozzify/lib.sh\nrole=api\ncompose --profile '*' " + operation
    return remote(ssh, cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE).stdout.splitlines()


# The installed publisher reads and validates the entire pg_dump before upload.
# A distinct service invocation pipes just this run's receipt back to the client.
# The VM has no read permissions on the bucket and no access to retained keys.
CAPTURE = r"""
source /opt/vozzify/lib.sh
role=data
if systemctl is-active --quiet vozzify-restore.service; then
  systemctl stop vozzify-restore.service
fi
if systemctl is-active --quiet vozzify-metabase.service; then
  systemctl stop vozzify-metabase.service
fi
compose exec -T postgres psql -XAt -U vozzify -d vozzify -v ON_ERROR_STOP=1 \
  -c "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()
      AND client_addr IS NOT NULL AND client_addr NOT IN ('127.0.0.1', '::1')" | grep -qx 0
systemd-run --quiet --wait --pipe --collect --property=EnvironmentFile=/etc/vozzify/backup.env \
  --property=StateDirectory=vozzify-backup --property=StateDirectoryMode=0700 \
  --property=UMask=0077 --property=LimitFSIZE=5000000000 --property=RuntimeMaxSec=45min \
  --setenv=AWS_EC2_METADATA_DISABLED=true /usr/bin/python3 -B /opt/vozzify/backup/backup.py publish >&2
compose exec -T redis sh -ec '
  REDISCLI_AUTH=$(sed -n "s/^requirepass //p" /run/secrets/redis.conf) redis-cli SAVE | grep -qx OK
  redis-check-rdb /data/dump.rdb >/dev/null
  sha256sum /data/dump.rdb >&2
  cat /data/dump.rdb
'
"""


def capture(ssh, path):
    with path.open("xb") as stream:
        path.chmod(0o600)
        receipt = remote(ssh, CAPTURE, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.PIPE).stderr
    rows = re.findall(rb"^Verified (hourly/[0-9TZ-]+\.dump) \(([1-9][0-9]*) bytes\)$", receipt, re.M)
    if len(rows) != 1:
        raise SystemExit("Missing verified PostgreSQL receipt for this run")
    with path.open("rb") as stream:
        if stream.read(5) != b"REDIS":
            raise SystemExit("Invalid queue snapshot")
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256")
    if digest.hexdigest().encode() + b"  /data/dump.rdb" not in receipt.splitlines():
        raise SystemExit("Queue snapshot checksum mismatch")
    return rows[0][0].decode(), int(rows[0][1]), base64.b64encode(digest.digest()).decode()


def head(bucket, key, size):
    obj = aws("s3api", "head-object", "--bucket", bucket, "--key", key, "--checksum-mode", "ENABLED")
    if (size <= 0 or obj["ContentLength"] != size or obj["ServerSideEncryption"] != "AES256"
            or not re.fullmatch(r"[A-Za-z0-9+/]{43}=", obj.get("ChecksumSHA256", ""))):
        raise SystemExit("Backup size, encryption or checksum not verified")
    return obj


def verify(record):
    pair = re.fullmatch(r"(retained/[0-9]{8}T[0-9]{6}Z-[a-f0-9]{32})/postgres\.dump", record["postgres"])
    if not pair or record["redis"] != pair[1] + "/queue.rdb":
        raise SystemExit("Expected a matching pair of retained backups")
    for kind in ("postgres", "redis"):
        obj = head(record["bucket"], record[kind], record["sizes"][kind])
        if obj["ChecksumSHA256"] != record["checksums"][kind] or obj.get("Expiration"):
            raise SystemExit(f"Failed retention or checksum check for {kind}")


def retain(bucket, data):
    prefix = f"retained/{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid4().hex}"
    pg, queue = prefix + "/postgres.dump", prefix + "/queue.rdb"
    options = ["--bucket", bucket, "--server-side-encryption", "AES256", "--checksum-algorithm", "SHA256"]
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "queue.rdb"
        source, size, redis_hash = capture(data, path)
        original = head(bucket, source, size)
        aws("s3api", "copy-object", *options, "--key", pg, "--copy-source", bucket + "/" + source,
            "--copy-source-if-match", original["ETag"])
        aws("s3api", "put-object", *options, "--key", queue, "--checksum-sha256", redis_hash,
            "--if-none-match", "*", "--body", str(path))
        record = dict(bucket=bucket, postgres=pg, redis=queue,
                      sizes=dict(postgres=size, redis=path.stat().st_size),
                      checksums=dict(postgres=original["ChecksumSHA256"], redis=redis_hash))
        verify(record)
        return record


@contextmanager
def paused(api):
    """Drain public traffic first. Recover the prior runtime only on failure."""
    running = api_compose(api, "ps --services --status running")
    services = [name for name in ("api", "web", "caddy") if name.encode() in running]
    try:
        for name in reversed(services):
            api_compose(api, "stop " + name)
        if set(api_compose(api, "ps --services")) - {b"web-redis"}:
            raise SystemExit("API host still has active writers")
        yield
    except BaseException:
        if services:
            api_compose(api, "start " + " ".join(services))
        raise


def prepare(stack):
    bucket = stack["bucket"]
    if not re.fullmatch(r"vozzify-pg-[a-z0-9-]+", bucket):
        raise SystemExit("Unexpected backup bucket")
    with locked("api") as api, locked("data") as data:
        remote(data, f"grep -Fxq BACKUP_BUCKET={bucket} /etc/vozzify/backup.env", stdin=subprocess.DEVNULL)
        with paused(api):
            return retain(bucket, data)
