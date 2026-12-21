"""Reconcile only the log forwarders on the SST-managed Lightsail hosts."""

import argparse
import io
import os
import re
import tarfile

import control
from cloud import HOSTS, ROOT, aws, connection, remote, settings


FILES = ("collect.py", "sanitize.py", "sources.py", "fluent-bit.conf", "parser.conf",
         "compose.yaml", "vozzify-log-source.service", "install.sh")


def credentials(role):
    prefix = f"/vozzify/production/{role.title()}Logs"
    names = [prefix + "KeyId", prefix + "Secret"]
    result = aws("ssm", "get-parameters", "--with-decryption", "--names", *names)
    values = {p["Name"]: p["Value"] for p in result["Parameters"] if p["Type"] == "SecureString"}
    key, secret = (values.get(name, "") for name in names)
    if not re.fullmatch("[A-Z0-9]{20}", key) or not re.fullmatch("[a-zA-Z0-9/+=]{40}", secret):
        raise SystemExit("Missing logging credentials. Check the SST deployment.")
    return (f"[default]\naws_access_key_id = {key}\naws_secret_access_key = {secret}\n").encode()


def bundle(role):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name in FILES:
            archive.add(ROOT / "logging" / name, arcname=name)
        content = credentials(role)
        info = tarfile.TarInfo("credentials")
        info.size, info.mode = len(content), 0o600
        archive.addfile(info, io.BytesIO(content))
    return stream.getvalue()


def install(role):
    if role not in HOSTS:
        raise ValueError("Unexpected host")
    with connection(role) as ssh:
        remote(ssh, """
          umask 077
          work=$(mktemp -d /run/vozzify-logs.XXXXXXXX)
          trap 'rm -rf -- "$work"' EXIT
          cd "$work"
          tar --no-same-owner -xf -
          bash install.sh """ + role, input=bundle(role))


def reconcile(target):
    roles = ["data", "api"] if target == "all" else [target]
    for role in roles:
        print(f"Reconciling {role} log delivery", flush=True)
        install(role)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=["all", *HOSTS], default="all", nargs="?")
    args = parser.parse_args()
    with control.exclusive("logs"):
        settings()
        reconcile(args.host)
