"""Accept a single typed release request. Never execute code from the bucket."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

STATE = Path("/etc/vozzify/delivery.json")
LOCK = Path("/run/vozzify-operation.lock")
APPLY = Path(__file__).with_name("apply.sh")
DESIRED = "production/desired.json"
CURRENT = "production/current.json"


def validate(request):
    if not isinstance(request, dict) or set(request) != {"sha", "run", "api", "web", "issued"}:
        raise ValueError("Unexpected release fields")
    if type(request["issued"]) is not int:
        raise ValueError("Missing release time")
    for key, pattern in [("run", r"[1-9][0-9]{0,19}-[1-9][0-9]{0,5}"),
                         ("sha", r"[a-f0-9]{40}"), ("api", r"-|sha256:[a-f0-9]{64}"),
                         ("web", r"-|sha256:[a-f0-9]{64}")]:
        if not isinstance(request[key], str) or not re.fullmatch(pattern, request[key]):
            raise ValueError("Invalid release field")
    if request["api"] == request["web"] == "-":
        raise ValueError("No image to deploy")


def persist(data):
    tmp = STATE.with_suffix(".new")
    with tmp.open("w") as output:
        json.dump(data, output)
        output.flush()
        os.fsync(output.fileno())
    tmp.replace(STATE)


def publish(s3, bucket, state):
    result = state["result"]

    def put(key):
        s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(result).encode(),
                      ContentType="application/json", ServerSideEncryption="AES256")

    if result["status"] == "success":
        put(CURRENT)
    put("production/results/" + result["run"] + ".json")
    persist({"result": result, "sent": True})
    print("Release", result["run"], result["sha"], result["status"])


def process(s3, bucket, request):
    state = json.loads(STATE.read_text()) if STATE.exists() else None
    # Retry a lost acknowledgement, never a migration with an uncertain outcome.
    if state and not state["sent"]:
        publish(s3, bucket, state)
    if request == {}:
        return
    validate(request)
    if state:
        previous = state["result"]
        if request["run"] == previous["run"] or request["issued"] <= previous["issued"]:
            return
    if not -60 <= time.time() - request["issued"] <= 600:
        return
    with LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        result = {**request, "status": "interrupted"}
        persist({"result": result, "sent": False})
        code = subprocess.run(["/usr/bin/bash", str(APPLY), request["api"], request["web"]],
                              stdin=subprocess.DEVNULL, pass_fds=(lock.fileno(),)).returncode
        result["status"] = {0: "success", 1: "failed", 2: "rollback_failed"}.get(code, "interrupted")
        pending = {"result": result, "sent": False}
        persist(pending)
        publish(s3, bucket, pending)


def poll(s3, bucket):
    if not re.fullmatch("vozzify-delivery-[0-9]{12}", bucket):
        raise ValueError("Wrong delivery bucket")
    response = s3.get_object(Bucket=bucket, Key=DESIRED, Range="bytes=0-2048")
    body = response["Body"].read()
    if len(body) > 2048:
        raise ValueError("Oversized request")
    process(s3, bucket, json.loads(body))


if __name__ == "__main__":
    import boto3
    from botocore.config import Config
    os.umask(0o077)
    try:
        options = Config(connect_timeout=5, read_timeout=12, retries={"max_attempts": 2})
        poll(boto3.client("s3", region_name="sa-east-1", config=options), sys.argv[1])
    except Exception as error:
        sys.exit(f"Delivery check failed ({type(error).__name__})")
