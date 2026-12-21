"""Remove replaceable resources only after verifying durable copies of both stores."""
import json
import subprocess
import time

import archive
import control
from cloud import HOSTS, aws, connection, outputs, remote


def inventory():
    instances = {}
    page = []
    while True:
        response = aws("lightsail", "get-instances", *page)
        for host in response["instances"]:
            if host["name"] in HOSTS.values():
                if not any(t["key"] == "Project" and t["value"] == "vozzify" for t in host["tags"]):
                    raise SystemExit("Unexpected Lightsail ownership")
                instances[host["name"]] = host["arn"]
        if not response.get("nextPageToken"):
            return instances
        page = ["--page-token", response["nextPageToken"]]


def validate(record, config, instances):
    if (record["account"] != config["account"] or record["phase"] not in ("retire", "offline")
            or set(record["instances"]) != set(HOSTS.values())
            or not instances.items() <= record["instances"].items()
            or record["archive"]["bucket"] != outputs()["bucket"]):
        raise SystemExit("Shutdown record does not match this deployment")
    if record["phase"] == "retire" and instances != record["instances"]:
        raise SystemExit("Cannot retire a partially missing deployment")
    archive.verify(record["archive"])


def begin(config, instances):
    if set(instances) != set(HOSTS.values()):
        raise SystemExit("Expected both AWS hosts to make fresh backups")
    stack = outputs()
    aws("s3api", "head-bucket", "--bucket", stack["bucket"], "--expected-bucket-owner", config["account"])
    print("Stopping writers and verifying PostgreSQL and Redis backups...", flush=True)
    receipt = archive.prepare(stack)
    record = dict(account=config["account"], instances=instances, archive=receipt, phase="retire")
    control.write_json(control.PENDING, record)
    return record


def retire(record):
    # Only the first deploy can unprotect the two instances. It also removes
    # the web and monitoring before the second deploy drops the compute.
    for role in HOSTS:
        with connection(role) as ssh:
            remote(ssh, """
              if tailscale ip -4 >/dev/null 2>&1; then
                tailscale logout
              fi
            """, stdin=subprocess.DEVNULL)
    control.sst("deploy", "retire")
    record["phase"] = "offline"
    control.write_json(control.PENDING, record)


def finish(config, record):
    for _ in range(30):
        if not inventory():
            break
        time.sleep(4)
    else:
        raise SystemExit("Waiting for Lightsail deletion. Resume with nub run aws:down.")
    stack = outputs()
    if any(k in stack for k in ("apiIp", "dataIp", "apiPublicIp", "web")) or stack["bucket"] != record["archive"]["bucket"]:
        raise SystemExit("Unexpected shutdown outputs. Check the SST deployment.")
    # Only forget pins after AWS confirms both old machines no longer exist.
    for host in HOSTS.values():
        (control.LOCAL / (host + ".known_hosts")).unlink(missing_ok=True)
    (control.LOCAL / "network.json").unlink(missing_ok=True)
    control.write_json(control.LOCAL / "settings.json", config | {"mode": "restore", "previewDiff": False})
    control.PENDING.replace(control.LOCAL / "last-shutdown.json")
    print("AWS application removed. Backups remain in S3. Next aws:up starts in restore mode.")


def down(config):
    instances = inventory()
    pending = control.PENDING.exists()
    if not instances and not pending:
        if (control.LOCAL / "last-shutdown.json").exists() and "apiIp" not in outputs():
            print("Already down. Retained backups are unchanged.")
            return
        raise SystemExit("No matching deployment. No resources were removed.")
    control.confirm(
        f"Account {config['account']} (sa-east-1). Permanently delete both Lightsail machines, "
        "their disks, the static IP, web and monitoring. DNS stays unchanged. "
        "Confirm external writers are stopped and integration credentials are saved. "
        "PostgreSQL and Redis backups will remain in S3.",
        "DELETE vozzify/production",
    )
    record = json.loads(control.PENDING.read_text()) if pending else begin(config, instances)
    validate(record, config, instances)
    receipt = record["archive"]
    for kind in ("postgres", "redis"):
        print(f"Verified s3://{receipt['bucket']}/{receipt[kind]}", flush=True)
    if record["phase"] == "retire":
        retire(record)
        validate(record, config, inventory())
    control.sst("deploy", "offline")
    finish(config, record)
