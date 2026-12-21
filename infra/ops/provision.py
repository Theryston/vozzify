"""Initialize only the instances from this deployment. Never start API workers."""
import argparse
import io
import ipaddress
import os
import re
import tarfile
from concurrent.futures import ThreadPoolExecutor

from cloud import ROOT, HOSTS, aws, connection, outputs, remote, settings

COMMON = {"POSTGRES_PASSWORD": "PostgresPassword", "REDIS_PASSWORD": "RedisPassword",
          "SONIC_PASSWORD": "SonicPassword"}
EXTRA = {"api": {"WEB_REDIS_PASSWORD": "WebRedisPassword",
                 "REVALIDATE_SECRET": "RevalidateSecret"},
         "data": {"AWS_ACCESS_KEY_ID": "BackupKeyId", "AWS_SECRET_ACCESS_KEY": "BackupSecret"}}


def parameters(role):
    mapping = {**COMMON, **EXTRA[role]}
    names = ["/vozzify/production/" + name for name in mapping.values()]
    response = aws("ssm", "get-parameters", "--with-decryption", "--names", *names)
    values = {x["Name"].split("/")[-1]: x["Value"] for x in response["Parameters"]}
    return {k: values[v] for k, v in mapping.items()}


def environments(role, config, stack, secrets):
    env = dict(HOST_ROLE=role, PRIVATE_IP=stack[role+"Ip"], DATA_IP=stack["dataIp"],
               API_IP=stack["apiIp"], POSTGRES_DB="vozzify", POSTGRES_USER="vozzify")
    backup = {}
    for name, value in secrets.items():
        if name.startswith("AWS_"):
            backup[name] = value
        else:
            env[name] = value
    if role == "data":
        backup.update(AWS_DEFAULT_REGION="sa-east-1", BACKUP_BUCKET=stack["bucket"])
        if config.get("restoreClientIp"):
            env["RESTORE_CLIENT_IP"] = str(ipaddress.IPv4Address(config["restoreClientIp"]))
    else:
        env["VPC_CIDR"] = config["vpcCidr"]
        if config.get("image"):
            if not re.fullmatch(r"ghcr\.io/theryston/vozzify/api@sha256:[0-9a-f]{64}", config["image"]):
                raise SystemExit("Expected a GHCR digest")
            env["API_IMAGE"] = config["image"]
    return env, backup


def add_env(archive, name, values):
    if any("\n" in x or "\r" in x for x in values.values()):
        raise ValueError("Invalid environment entry")
    content = "".join(f"{k}={v}\n" for k, v in values.items()).encode()
    item = tarfile.TarInfo(name)
    item.size, item.mode = len(content), 0o600
    archive.addfile(item, io.BytesIO(content))


def bundle(role, env, backup):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for path in (ROOT / "hosts").iterdir():
            if path.name in ("Caddyfile", "integrations.env.example", role + ".yaml") or (
                path.is_file() and path.suffix in (".sh", ".py") and not path.name.startswith("test")
            ):
                archive.add(path, "opt/vozzify/" + path.name)
        add_env(archive, "opt/vozzify/.env", env)
        if role == "data":
            archive.add(ROOT / "ops/restore.sh", "opt/vozzify/restore.sh")
            for path in (ROOT / "backup").iterdir():
                if path.suffix in (".sh", ".py", ".timer", ".service"):
                    archive.add(path, "opt/vozzify/backup/" + path.name)
            add_env(archive, "etc/vozzify/backup.env", backup)
    return stream.getvalue()


def provision(role, config):
    stack = outputs()
    env, backup = environments(role, config, stack, parameters(role))
    with connection(role, bootstrap=True) as ssh:
        remote(ssh, """
          cloud-init status --wait >/dev/null
          test ! -e /etc/vozzify/activated
          test ! -e /etc/vozzify/restored
          install -d -m 700 /opt/vozzify /etc/vozzify
          tar --no-same-owner -xf - -C /
          cd /opt/vozzify
          bash install.sh
          if test -f backup/install.sh; then bash backup/install.sh; fi
        """, input=bundle(role, env, backup))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=["all", *HOSTS], default="all", nargs="?")
    host = parser.parse_args().host
    config = settings()
    if config["mode"] != "restore":
        raise SystemExit("Bootstrap is only for the restore phase")
    vpc = aws("ec2", "describe-vpcs", "--filters", "Name=is-default,Values=true")
    config["vpcCidr"] = vpc["Vpcs"][0]["CidrBlock"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(provision, role, config) for role in (HOSTS if host == "all" else [host])]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
