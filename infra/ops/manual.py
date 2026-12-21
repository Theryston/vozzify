"""Create durable manual PostgreSQL backups and restore a trusted application dump."""

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from uuid import uuid4

import archive
import control
from cloud import ROOT, aws, outputs, remote, settings


# Isolate the receipt from previous or scheduled runs of the same publisher.
PUBLISH = r"""
systemd-run --quiet --wait --pipe --collect --property=EnvironmentFile=/etc/vozzify/backup.env \
  --property=StateDirectory=vozzify-backup --property=StateDirectoryMode=0700 \
  --property=UMask=0077 --property=LimitFSIZE=5000000000 --property=RuntimeMaxSec=45min \
  --setenv=AWS_EC2_METADATA_DISABLED=true /usr/bin/python3 -B /opt/vozzify/backup/backup.py publish
"""


def bucket_for(config):
    bucket = outputs()["bucket"]
    if not re.fullmatch(r"vozzify-pg-[a-z0-9-]+", bucket):
        raise SystemExit("Unexpected backup bucket")
    aws("s3api", "head-bucket", "--bucket", bucket, "--expected-bucket-owner", config["account"])
    return bucket


def verify_host(data, bucket):
    remote(data, f"grep -Fxq BACKUP_BUCKET={bucket} /etc/vozzify/backup.env", stdin=subprocess.DEVNULL)


def publish(bucket):
    with archive.locked("data") as data:
        verify_host(data, bucket)
        receipt = remote(data, PUBLISH, stdin=subprocess.DEVNULL, capture_output=True).stdout
        rows = re.findall(rb"^Verified (hourly/[0-9TZ-]+\.dump) \(([1-9][0-9]*) bytes\)$", receipt, re.M)
        if len(rows) != 1:
            raise SystemExit("Missing a fresh verified backup receipt")
        source, size = rows[0][0].decode(), int(rows[0][1])
        old = archive.head(bucket, source, size)
        key = f"manual/{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid4().hex}.dump"
        aws("s3api", "copy-object", "--bucket", bucket, "--key", key, "--server-side-encryption",
            "AES256", "--checksum-algorithm", "SHA256", "--copy-source", bucket + "/" + source,
            "--copy-source-if-match", old["ETag"])
        saved = archive.head(bucket, key, size)
        if saved["ChecksumSHA256"] != old["ChecksumSHA256"] or saved.get("Expiration"):
            raise SystemExit("Manual copy checksum or retention check failed")
        return key, saved["ChecksumSHA256"]


def download(bucket, key, path, expected=None):
    info = aws("s3api", "get-object", "--bucket", bucket, "--key", key,
               "--checksum-mode", "ENABLED", str(path))
    path.chmod(0o600)
    with path.open("rb") as stream:
        digest = base64.b64encode(hashlib.file_digest(stream, "sha256").digest()).decode()
    if (info.get("ServerSideEncryption") != "AES256" or info.get("ChecksumSHA256") != digest
            or (expected is not None and expected != digest)):
        raise SystemExit("S3 backup verification failed")


def backup(output):
    if output and (output.is_symlink() or output.exists() or not output.parent.is_dir()):
        raise SystemExit("Choose a new local filename in an existing directory")
    bucket = bucket_for(settings())
    key, checksum = publish(bucket)
    print(f"s3://{bucket}/{key}", flush=True)
    if output:
        # Only expose a verified file, and never replace another backup.
        with tempfile.TemporaryDirectory(dir=output.parent) as directory:
            path = Path(directory) / "verified.dump"
            download(bucket, key, path, checksum)
            os.link(path, output)
        print(f"Verified local copy at {output}")


@contextmanager
def source_file(source):
    if not source.startswith("s3://"):
        path = Path(source)
        if path.is_symlink() or not path.is_file():
            raise SystemExit("Expected a regular PostgreSQL backup file")
        yield path
        return
    bucket = bucket_for(settings())
    owner, _, key = source[5:].partition("/")
    if owner != bucket or not re.fullmatch(
        r"(?:(?:hourly|daily|manual)/[A-Za-z0-9-]+|retained/[A-Za-z0-9-]+/postgres)\.dump", key
    ):
        raise SystemExit("Use a PostgreSQL archive URI from this stack's backup bucket")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "source.dump"
        download(bucket, key, path)
        yield path


def database(data, suffix, operation, stream=subprocess.DEVNULL):
    script = (ROOT / "ops/manual-db.sh").read_text()
    command = f"suffix={suffix}\noperation={operation}\n" + script
    return remote(data, command, stdin=stream, capture_output=True).stdout.strip()


def retain_before_restore(api, data, bucket, suffix):
    with archive.paused(api):
        saved = archive.retain(bucket, data)
        for kind in ("postgres", "redis"):
            print(f"Before restore: s3://{bucket}/{saved[kind]}", flush=True)
        # Mark a running deployment for manual review *before* attempting
        # the transaction. An SSH disconnect can mask a successful commit.
        remote(api, f"""
          if test -f /etc/vozzify/activated; then
            umask 077
            echo {suffix} > /etc/vozzify/restore-review
          fi
        """, stdin=subprocess.DEVNULL)


def pause_and_replace(api, data, bucket, suffix):
    # Archive closes the reporting pool before checking for external clients.
    check = "if systemctl is-active --quiet vozzify-metabase.service; then echo active; fi"
    reporting = remote(data, check, stdin=subprocess.DEVNULL, capture_output=True).stdout == b"active\n"
    try:
        retain_before_restore(api, data, bucket, suffix)
    except BaseException:
        if reporting:
            remote(data, "systemctl start vozzify-metabase.service", stdin=subprocess.DEVNULL)
        raise
    # A lost SSH session after COMMIT is ambiguous. Never restart workers
    # against an unknown state or drop the prior database.
    print(f"Rollback database after commit: vozzify_previous_{suffix}", flush=True)
    try:
        database(data, suffix, "swap")
    except BaseException:
        print("Check the database and backup timer before retrying. Web, API and workers remain paused.",
              file=sys.stderr)
        raise
    print("Restore committed and hourly backup refreshed. Web, API and workers remain paused.")
    if reporting:
        # The new database lacks the grants removed by pg_restore --no-acl.
        # The caller already holds the data host lock. Keep the listener off
        # if this dump is too old for the current reporting schema.
        remote(data, """
          source /opt/vozzify/lib.sh
          role=data
          compose exec -T postgres psql -Xq -v ON_ERROR_STOP=1 -U vozzify -d vozzify
          systemctl start vozzify-metabase.service
        """, input=(ROOT / "ops/metabase.sql").read_bytes())
    print("Reconcile BullMQ jobs and external caches before resuming with nub run aws:deploy.")


def replace(stream):
    config = settings()
    bucket = bucket_for(config)
    control.confirm(
        f"Restore the trusted dump to vozzify in AWS account {config['account']} (sa-east-1). "
        "Stop external writes first. Web, API and workers will stay paused. The old database "
        "will be retained and Redis jobs will not be replaced.",
        "RESTORE vozzify/production",
    )
    suffix = uuid4().hex
    with archive.locked("api") as api, archive.locked("data") as data:
        verify_host(data, bucket)
        result = database(data, suffix, "stage", stream)
        try:
            counts = re.fullmatch(rb"([0-9]+)\|([0-9]+)\s+ALTER DATABASE", result)
            if not counts:
                raise SystemExit("Unexpected restore validation result")
            print(f"Staged {int(counts[1])} users and {int(counts[2])} tracks", flush=True)
            pause_and_replace(api, data, bucket, suffix)
        except BaseException:
            # On successful rename this unique staging name no longer exists.
            database(data, suffix, "discard")
            raise


def restore(source, check_only):
    with source_file(source) as path, path.open("rb", buffering=0) as stream:
        if stream.read(5) != b"PGDMP":
            raise SystemExit("Expected a trusted PostgreSQL 17 pg_dump -Fc archive")
        stream.seek(0)
        if check_only:
            subprocess.run([sys.executable, "-B", str(ROOT / "backup/drill.py"),
                            str(path.resolve())], check=True)
            return
        replace(stream)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    create = actions.add_parser("backup", help="Retain a fresh PostgreSQL backup in S3")
    create.add_argument("--output", type=Path, help="Also save a new local file")
    recover = actions.add_parser("restore", help="Restore to AWS or validate in local Docker")
    recover.add_argument("source", help="Trusted local custom-format dump or S3 URI")
    recover.add_argument("--check-only", action="store_true", help="Only rehearse in isolated local Docker")
    args = parser.parse_args()
    if args.action == "restore" and args.check_only:
        restore(args.source, True)
        return
    with control.exclusive(args.action):
        if args.action == "backup":
            backup(args.output)
        else:
            restore(args.source, False)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"Operation failed (exit {error.returncode}). Check the last step before retrying.")
    except (KeyError, OSError, ValueError) as error:
        sys.exit(f"Backup or restore stopped: {error}")
    except KeyboardInterrupt:
        sys.exit("Interrupted. Check database and services before retrying.")
