"""Bounded, read-only access to Docker's local driver and selected journal units."""

from datetime import datetime, timezone
import http.client
import json
import socket
import struct
import subprocess


CONTAINERS = {
    "api": {"api": "api", "web": "web", "web-redis": "redis-web", "caddy": "caddy"},
    "data": {"postgres": "postgres", "redis": "redis-api", "sonic": "sonic"},
}
UNITS = ["docker.service", "vozzify-ingress.service", "tailscaled.service"]
TAIL = 300


class Docker(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(4)
        self.sock.connect("/run/docker.sock")


def frames(response):
    # Non-TTY Docker logs use a multiplexed stream with an 8-byte header.
    while header := response.read(8):
        if len(header) != 8 or header[0] not in (1, 2):
            raise OSError("Invalid Docker log header")
        length = struct.unpack(">I", header[4:])[0]
        if length > 1_048_576:
            raise OSError("Oversized Docker log frame")
        payload = response.read(length)
        if len(payload) != length:
            raise OSError("Truncated Docker log frame")
        stamp, _, line = payload.partition(b" ")
        yield int(datetime.fromisoformat(stamp.decode("ascii")).timestamp()), line[:8192].decode(
            "utf-8", "replace")


def container_logs(name, start, end):
    client = Docker("localhost")
    try:
        # Poll fixed names so container replacements don't require a new subscription.
        client.request("GET", f"/v1.45/containers/{name}/logs?stdout=1&stderr=1&timestamps=1"
                       f"&since={start}&until={end}&tail={TAIL}")
        with client.getresponse() as response:
            if response.status == 404:
                raise FileNotFoundError("Container not deployed")
            if response.status != 200:
                raise OSError("Cannot read Docker logs")
            yield from frames(response)
    finally:
        client.close()


def journal(units, start, end):
    command = [
        "journalctl", "--no-pager", "--quiet", "--output=json", "--output-fields=MESSAGE,_SYSTEMD_UNIT",
        f"--since=@{start}", f"--until=@{end}", f"--lines={TAIL}",
        *[f"--unit={unit}" for unit in units],
    ]
    for line in subprocess.check_output(command, timeout=4).splitlines():
        item = json.loads(line)
        if isinstance(item.get("MESSAGE"), str):
            message = item["MESSAGE"][:8192]
            if item.get("_SYSTEMD_UNIT") in UNITS:
                message = json.dumps({"unit": item["_SYSTEMD_UNIT"], "message": message[:4000]})
            yield int(item["__REALTIME_TIMESTAMP"]) // 1_000_000, message


def sources(role, start, end):
    for name, service in CONTAINERS[role].items():
        yield service, container_logs(f"vozzify-{role}-{name}-1", start, end)
    if role == "data":
        yield "backup", journal(["vozzify-backup.service"], start, end)
    yield f"system-{role}", journal(UNITS, start, end)


def timestamp(second):
    return datetime.fromtimestamp(second, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
