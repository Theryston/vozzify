"""Use the active AWS profile and one short-lived, host-verified SSH session."""
import ipaddress
import json
import os
import shlex
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGION = "sa-east-1"
HOSTS = {"api": "vozzify-api-host", "data": "vozzify-data"}


def aws(*args):
    result = subprocess.run(
        ["aws", *args, "--region", REGION, "--output", "json"],
        check=True, stdout=subprocess.PIPE, env={**os.environ, "AWS_PAGER": ""},
    )
    return json.loads(result.stdout or b"{}")


def settings():
    config = json.loads((ROOT / ".local/settings.json").read_text())
    if aws("sts", "get-caller-identity")["Account"] != config["account"]:
        raise SystemExit("Wrong AWS account")
    return config


def outputs():
    return json.loads((ROOT / ".sst/outputs.json").read_text())


def describe(role):
    name = HOSTS[role]
    host = aws("lightsail", "get-instance", "--instance-name", name)["instance"]
    if host["state"]["name"] != "running" or host["name"] != name:
        raise SystemExit(f"Expected a running {name}")
    if not any(t["key"] == "Project" and t["value"] == "vozzify" for t in host["tags"]):
        raise SystemExit("Unexpected host tags")
    if host["privateIpAddress"] != outputs()[role + "Ip"]:
        raise SystemExit("SST output does not match the host")
    return host


@contextmanager
def connection(role, *, bootstrap=False):
    host = describe(role)
    result = aws("lightsail", "get-instance-access-details",
                 "--instance-name", host["name"], "--protocol", "ssh")
    access = result["accessDetails"]
    address = str(ipaddress.IPv4Address(access["ipAddress"]))
    if host["publicIpAddress"] != address or access["username"] != "ubuntu":
        raise SystemExit("Unexpected SSH destination")
    keys = access.get("hostKeys", [])

    with tempfile.TemporaryDirectory() as directory:
        key = Path(directory) / "tempkey"
        key.write_text(access["privateKey"].strip() + "\n")
        key.chmod(0o600)
        key.with_name("tempkey-cert.pub").write_text(access["certKey"].strip() + "\n")
        alias = host["name"]
        known = ROOT / ".local" / (alias + ".known_hosts")
        base = ["ssh", "-F", "/dev/null", "-i", str(key), "-o", "IdentitiesOnly=yes",
                "-o", "BatchMode=yes", "-o", f"HostKeyAlias={alias}",
                "-o", f"UserKnownHostsFile={known}", "-o", "ConnectTimeout=15",
                "-o", "ServerAliveInterval=20"]
        target = f"ubuntu@{address}"
        if not known.exists() and keys:
            known.write_text("".join(
                f"{alias} {k['algorithm']} {k['publicKey']}\n" for k in keys
            ))
        if not known.exists() and bootstrap:
            # Lightsail often returns no host keys before the first SSH session.
            # Pin once on a fresh server, before sending any service credentials.
            ip = ipaddress.IPv4Address(host["privateIpAddress"])
            subprocess.run([*base, "-o", "StrictHostKeyChecking=accept-new", target,
                            f"ip -o -4 address show | grep -Fq ' {ip}/'"],
                           check=True, stdin=subprocess.DEVNULL)
        yield [*base, "-o", "StrictHostKeyChecking=yes", target]


def remote(ssh, command, **opts):
    return subprocess.run([*ssh, "sudo -n bash -euo pipefail -c " + shlex.quote(command)],
                          check=True, **opts)
