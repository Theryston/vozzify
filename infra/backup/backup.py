"""Create a PostgreSQL archive and publish only validated dumps."""

import argparse
import base64
import fcntl
import hashlib
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


COMPOSE = Path("/opt/vozzify/data.yaml")
STATE = Path("/var/lib/vozzify-backup")
MAX_BYTES = 5_000_000_000  # Single PutObject. Fail before exhausting the DB disk.


def command(args, *, phase, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL):
    # PostgreSQL errors may include row contents. AWS errors can include headers.
    try:
        env = None
        if args[0] == "docker":
            env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
        return subprocess.run(
            args, check=True, stdout=stdout, stdin=stdin, stderr=subprocess.DEVNULL, env=env
        ).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(f"{phase} failed") from error


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return base64.b64encode(digest.digest()).decode("ascii")


def snapshot(path, compose=COMPOSE):
    service = ["docker", "compose"]
    if compose == COMPOSE:
        service += ["--env-file", "/opt/vozzify/.env"]
    service += ["-f", str(compose), "exec", "-T", "postgres"]
    with path.open("xb") as output:
        try:
            command(
                service + [
                    "sh", "-ec",
                    'exec pg_dump -Fc -Z 3 -w -U "${POSTGRES_USER:?}" -d "${POSTGRES_DB:?}"',
                ],
                phase="pg_dump", stdout=output,
            )
            if path.stat().st_size == 0:
                raise RuntimeError("pg_dump returned an empty file")
            # Reading all data catches truncated payloads that --list alone misses.
            with path.open("rb") as archive:
                command(
                    service + ["pg_restore", "--file=/dev/null", "--no-owner", "--no-acl"],
                    phase="Archive validation", stdin=archive,
                )
        except BaseException:
            path.unlink(missing_ok=True)
            raise


def object_keys(now):
    # The watchdog uses the hourly object as the success signal for BOTH writes.
    if now.hour == 0:
        yield f"daily/{now:%Y-%m-%d}.dump"
    yield f"hourly/{now:%Y-%m-%dT%H-%M-%SZ}.dump"


def upload(path, bucket, key, digest):
    response = command([
        "aws", "s3api", "put-object",
        "--bucket", bucket, "--key", key, "--body", str(path),
        "--storage-class", "STANDARD", "--server-side-encryption", "AES256",
        "--checksum-algorithm", "SHA256", "--checksum-sha256", digest,
        "--query", "ChecksumSHA256", "--output", "text", "--no-cli-pager",
    ], phase=f"S3 upload of {key}", stdout=subprocess.PIPE)
    if response.strip() != digest.encode("ascii"):
        raise RuntimeError(f"Unexpected S3 checksum for {key}")
    print(f"Verified {key} ({path.stat().st_size} bytes)", flush=True)


def publish(state=STATE):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "BACKUP_BUCKET"):
        if not os.environ.get(name):
            raise RuntimeError(f"Missing {name}")
    if os.environ.get("AWS_DEFAULT_REGION") != "sa-east-1":
        raise RuntimeError("Expected AWS_DEFAULT_REGION=sa-east-1")
    with (state / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = state / "postgres.partial"
        path.unlink(missing_ok=True)  # Left behind after a power loss.
        now = datetime.now(timezone.utc)
        try:
            snapshot(path)
            if path.stat().st_size > MAX_BYTES:
                raise RuntimeError("Archive exceeds the single-upload safety limit")
            digest = checksum(path)
            for key in object_keys(now):
                upload(path, os.environ["BACKUP_BUCKET"], key, digest)
        finally:
            path.unlink(missing_ok=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("publish", help="systemd-only hourly job")
    local = actions.add_parser("snapshot", help="create a local archive without S3")
    local.add_argument("output", type=Path)
    local.add_argument("--compose", type=Path, default=COMPOSE)
    args = parser.parse_args()
    if args.action == "publish":
        publish()
    else:
        snapshot(args.output, args.compose)
        print(f"Verified local archive. SHA256 (base64) {checksum(args.output)}")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit(f"Local backup I/O failure (errno {error.errno})")
