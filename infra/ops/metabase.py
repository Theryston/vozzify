"""Provision a read-only reporting login and a single peer on a restored data host."""

import argparse
import io
import ipaddress
import os
import re
import secrets
import subprocess
import tarfile

import control
from cloud import REGION, ROOT, aws, connection, remote, settings

PARAMETER = "/vozzify/production/MetabaseReaderPassword"


def reader_password():
    response = aws("ssm", "get-parameters", "--with-decryption", "--names", PARAMETER)
    if response["Parameters"]:
        item = response["Parameters"][0]
        if item["Type"] != "SecureString" or not re.fullmatch("[a-f0-9]{64}", item["Value"]):
            raise SystemExit("Unexpected reader parameter")
        return item["Value"]
    value = secrets.token_hex(32)
    # Never use command-line arguments, local files or SST outputs for this value.
    subprocess.run(["aws", "ssm", "put-parameter", "--region", REGION, "--name", PARAMETER,
                    "--type", "SecureString", "--tier", "Standard", "--value", "file:///dev/stdin",
                    "--description", "Vozzify Production read-only reporting login"],
                   check=True, input=value.encode(), stdout=subprocess.DEVNULL)
    return value


def reader(ssh):
    prefix = """
        source /opt/vozzify/lib.sh
        initialize data
        test -f "$state/restored"
        sql() { compose exec -T postgres psql -Xq -v ON_ERROR_STOP=1 -U vozzify -d vozzify "$@"; }
    """
    remote(ssh, prefix + "sql", input=(ROOT / "ops/metabase.sql").read_bytes())
    password = reader_password()
    # psql prompts on stdin without a TTY and sends a verifier to the server.
    remote(ssh, prefix + r"""sql -c '\password metabase_reader'""",
           input=(password + "\n" + password + "\n").encode())


def listener(ssh, client):
    peer = ipaddress.IPv4Address(client)
    if peer not in ipaddress.ip_network("100.64.0.0/10"):
        raise ValueError("Expected a Tailscale peer")
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as files:
        for name in ("settings.py", "metabase-access.sh"):
            files.add(ROOT / "hosts" / name, arcname=name)
    remote(ssh, """
        umask 077
        work=$(mktemp -d /run/vozzify-metabase.XXXXXXXX)
        trap 'rm -rf -- "$work"' EXIT
        tar --no-same-owner -xf - -C "$work"
        test "$(cat /etc/vozzify/role)" = data
        install -m 600 "$work/settings.py" /opt/vozzify/settings.py.new
        mv /opt/vozzify/settings.py.new /opt/vozzify/settings.py
        bash "$work/metabase-access.sh" """ + str(peer), input=stream.getvalue())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=ipaddress.IPv4Address, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    with control.exclusive("metabase"):
        settings()
        with connection("data") as ssh:
            reader(ssh)
            listener(ssh, args.client)
    print("Reporting listener active. Test the existing Metabase connection.")


if __name__ == "__main__":
    main()
