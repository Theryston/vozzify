"""Install the production release receiver on the existing API Lightsail host."""

import io
import os
import re
import tarfile
import tempfile

import control
from cloud import ROOT, aws, connection, outputs, remote, settings


FILES = ("apply.sh", "receive.py", "vozzify-delivery.service", "vozzify-delivery.timer", "install.sh")
INITIAL = {"production/desired.json": b"{}", "production/current.json": b'{"sha":null}'}


def seed(bucket, account):
    target = ["--bucket", bucket, "--expected-bucket-owner", account]
    entries = aws("s3api", "list-objects-v2", *target, "--prefix", "production/", "--delimiter", "/")
    existing = {obj["Key"] for obj in entries.get("Contents", [])}
    for name, content in INITIAL.items():
        if name in existing:
            continue
        # A deployment could publish between the listing and this conditional write.
        with tempfile.NamedTemporaryFile() as body:
            body.write(content)
            body.flush()
            aws("s3api", "put-object", *target, "--key", name, "--content-type", "application/json",
                "--server-side-encryption", "AES256", "--if-none-match", "*", "--body", body.name)


def credentials():
    names = ["/vozzify/production/Delivery" + suffix for suffix in ("KeyId", "Secret")]
    result = aws("ssm", "get-parameters", "--with-decryption", "--names", *names)
    values = {item["Name"]: item["Value"] for item in result["Parameters"] if item["Type"] == "SecureString"}
    key, secret = (values.get(name, "") for name in names)
    if not re.fullmatch("[A-Z0-9]{20}", key) or not re.fullmatch("[a-zA-Z0-9/+=]{40}", secret):
        raise SystemExit("Missing or invalid delivery credentials. Check the SST deployment.")
    return f"[default]\naws_access_key_id = {key}\naws_secret_access_key = {secret}\n".encode()


def bundle():
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name in FILES:
            path = ROOT / "delivery" / name
            if path.is_symlink() or not path.is_file():
                raise SystemExit(f"Expected a regular delivery file: {name}")
            archive.add(path, arcname=name, recursive=False)
        content = credentials()
        info = tarfile.TarInfo("credentials")
        info.size, info.mode = len(content), 0o600
        archive.addfile(info, io.BytesIO(content))
    return stream.getvalue()


def reconcile():
    config = settings()
    account = config["account"]
    if config["mode"] != "public" or config.get("webHosting") != "lightsail":
        raise SystemExit("Delivery requires public Lightsail hosting")
    bucket = outputs().get("deliveryBucket")
    if not re.fullmatch("[0-9]{12}", account) or bucket != f"vozzify-delivery-{account}":
        raise SystemExit("Unexpected delivery bucket. Check the SST deployment.")
    payload = bundle()
    seed(bucket, account)
    with connection("api") as ssh:
        remote(ssh, """
          umask 077
          work=$(mktemp -d /run/vozzify-delivery.XXXXXXXX)
          trap 'rm -rf -- "$work"' EXIT
          cd "$work"
          tar --no-same-owner -xf -
          bash install.sh """ + bucket, input=payload)


if __name__ == "__main__":
    os.umask(0o077)
    with control.exclusive("delivery"):
        reconcile()
