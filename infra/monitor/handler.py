"""Check fresh, nonempty PostgreSQL archives without access to their contents."""

import os
from datetime import datetime, timedelta, timezone


def ensure_fresh(s3, bucket, now):
    cutoff = now - timedelta(minutes=75)
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="hourly/")
    for page in pages:
        for entry in page.get("Contents", []):
            if (
                entry["Key"].endswith(".dump")
                and entry["Size"] > 0
                and entry["LastModified"] >= cutoff
            ):
                return
    # The native Lambda Errors metric covers stale archives and failed checks.
    raise RuntimeError("No hourly PostgreSQL backup in S3 in the last 75 minutes")


def handler(event, context):
    import boto3

    ensure_fresh(boto3.client("s3"), os.environ["BACKUP_BUCKET"], datetime.now(timezone.utc))
