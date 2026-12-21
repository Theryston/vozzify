"""Publish pinned app images and wait for a matching receipt from Lightsail."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


def request(env):
    if (env["GITHUB_REPOSITORY"] != "Theryston/vozzify" or env["GITHUB_EVENT_NAME"] != "push"
            or env["GITHUB_REF"] != "refs/heads/main"):
        raise ValueError("Production requires a push to the upstream main branch")
    result = dict(sha=env["GITHUB_SHA"], issued=int(time.time()),
                  run=env["GITHUB_RUN_ID"] + "-" + env["GITHUB_RUN_ATTEMPT"],
                  api=env["API_DIGEST"] or "-", web=env["WEB_DIGEST"] or "-")
    if (not re.fullmatch(r"[a-f0-9]{40}", result["sha"])
            or not re.fullmatch(r"[1-9][0-9]{0,19}-[1-9][0-9]{0,5}", result["run"])
            or not re.fullmatch("vozzify-delivery-[0-9]{12}", env["DELIVERY_BUCKET"])):
        raise ValueError("Invalid release identity")
    if result["api"] == result["web"] == "-":
        raise ValueError("Expected at least one image")
    for field in ("api", "web"):
        if not re.fullmatch(r"-|sha256:[a-f0-9]{64}", result[field]):
            raise ValueError("Deploy requires immutable image digests")
    return result


def publish(bucket, release, path):
    path.write_text(json.dumps(release))
    subprocess.run(["aws", "s3api", "put-object", "--bucket", bucket, "--region", "sa-east-1",
                    "--key", "production/desired.json", "--body", str(path), "--content-type",
                    "application/json", "--server-side-encryption", "AES256"], check=True,
                   stdout=subprocess.DEVNULL)


def wait_for_host(bucket, release, path):
    # Least privilege deliberately excludes ListBucket, so missing keys return 403.
    key = "production/results/" + release["run"] + ".json"
    deadline = time.monotonic() + 1140
    while time.monotonic() < deadline:
        result = subprocess.run(["aws", "s3api", "get-object", "--bucket", bucket, "--region",
                                 "sa-east-1", "--key", key, str(path)], capture_output=True)
        if result.returncode:
            if not any(x in result.stderr for x in (b"AccessDenied", b"NoSuchKey", b"(403)")):
                raise SystemExit("Unable to read the deployment receipt")
            time.sleep(12)
            continue
        receipt = json.loads(path.read_bytes())
        if receipt != {**release, "status": "success"}:
            if receipt.get("status") == "rollback_failed":
                raise SystemExit("Rollback failed. Check production immediately.")
            raise SystemExit("No matching successful receipt. Check vozzify-delivery.service.")
        return
    raise SystemExit("Timed out waiting for production confirmation. Check the host before retrying.")


def check_public():
    for url in ("https://api.vozzify.com/v1/health/ready", "https://vozzify.com/pt-BR"):
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                        "--proto", "=https", "--retry", "3", "--max-time", "15", "--max-filesize",
                        "5242880", "-o", os.devnull, "-w", "%{response_code} " + url + "\\n", url],
                       check=True, timeout=80)


def main():
    release = request(os.environ)
    bucket = os.environ["DELIVERY_BUCKET"]
    head = subprocess.check_output(["gh", "api", "repos/Theryston/vozzify/git/ref/heads/main",
                                    "--jq", ".object.sha"], text=True).strip()
    if not re.fullmatch("[a-f0-9]{40}", head):
        raise SystemExit("Could not confirm the latest main revision")
    if head != release["sha"]:
        print("Superseded by a newer push. This revision will not be deployed.")
        return
    with tempfile.TemporaryDirectory() as work:
        publish(bucket, release, Path(work, "request.json"))
        print("Waiting for production to verify", release["sha"], flush=True)
        wait_for_host(bucket, release, Path(work, "receipt.json"))
    check_public()
    print("Production verified", release["sha"], release["api"], release["web"])


if __name__ == "__main__":
    main()
