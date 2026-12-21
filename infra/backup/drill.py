"""Verify a backup by restoring it into an isolated, disposable PostgreSQL 17."""

import argparse
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from backup import checksum, command


def download(bucket, key, path):
    os.environ["AWS_PAGER"] = ""
    expected = command([
        "aws", "s3api", "get-object",
        "--bucket", bucket, "--key", key, "--region", "sa-east-1",
        "--checksum-mode", "ENABLED", "--query", "ChecksumSHA256",
        "--output", "text", str(path),
    ], phase="S3 download", stdout=subprocess.PIPE)
    if expected.strip() != checksum(path).encode("ascii"):
        raise RuntimeError("Downloaded archive failed SHA-256 verification")


def wait_until_ready(target):
    # The image starts a temporary socket-only server during initialization.
    for _ in range(60):
        try:
            command(
                target + ["pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "drill"],
                phase="Checking PostgreSQL readiness",
            )
            return
        except RuntimeError:
            time.sleep(1)
    raise RuntimeError("PostgreSQL drill container did not become ready")


def restore(path):
    name = f"vozzify-drill-{uuid.uuid4().hex}"
    target = ["docker", "exec", "-i", name]
    database = ["-U", "postgres", "-d", "drill"]
    with path.open("rb") as archive:
        command([
            "docker", "run", "--pull=never", "--detach", "--rm", "--network=none",
            "--name", name, "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
            "-e", "POSTGRES_DB=drill", "postgres:17-alpine",
        ], phase="Starting drill container (requires a local postgres:17-alpine image)")
        try:
            wait_until_ready(target)
            command(
                target + ["pg_restore", "--no-owner", "--no-acl", "--single-transaction"]
                + database, stdin=archive, phase="Isolated restore",
            )
            counts = command(
                target + ["psql", "-XAt", "-v", "ON_ERROR_STOP=1"] + database + [
                    "-c", "SELECT (SELECT count(*) FROM public.users), "
                    "(SELECT count(*) FROM public.tracks)",
                ],
                phase="Reading restored tables", stdout=subprocess.PIPE,
            )
            users, tracks = (int(value) for value in counts.split(b"|"))
            print(f"Verified isolated restore with {users} users and {tracks} tracks")
        finally:
            command(
                ["docker", "rm", "--force", "--volumes", name],
                phase=f"Removing drill container {name}",
            )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("archive", type=Path, nargs="?")
    source.add_argument("--s3", nargs=2, metavar=("BUCKET", "KEY"))
    args = parser.parse_args()
    if args.archive:
        restore(args.archive)
    else:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "download.dump"
            download(*args.s3, path)
            restore(path)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit(f"Drill I/O failure (errno {error.errno})")
