"""Keep raw logs local. Persist each allowance before releasing the filtered batch."""

import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from sanitize import sanitize
from sources import CONTAINERS, TAIL, sources, timestamp


# At most 1.86 GB across two hosts in a 31-day month before retries.
HOURLY = 1_250_000
RESERVE = 4096
POLL = 15
STATE = Path("cursor.json")
OUTPUT = Path("feed/events.log")


class Batch:
    def __init__(self, role, now, state):
        self.system = f"system-{role}"
        self.now = now
        self.state = state
        self.payload = bytearray()
        if now // 3600 > state.get("hour", -1):
            state.update(hour=now // 3600, used=0, limited=False)
            self.notice("heartbeat", "Log collector running")

    def add(self, service, second, record, *, reserved=False):
        data = dict(record, service=service, time=timestamp(second))
        line = json.dumps(data, separators=(",", ":"), allow_nan=False).encode() + b"\n"
        # Allow for the per-event overhead and re-serialization by Fluent Bit.
        used = self.state["used"] + len(line) + 128
        if used > HOURLY - (0 if reserved else RESERVE):
            if not reserved:
                self.limit()
            return
        self.state["used"] = used
        self.payload.extend(line)

    def notice(self, event, message, level="info"):
        self.add(self.system, self.now, dict(event=event, message=message, level=level),
                 reserved=True)

    def limit(self):
        if not self.state["limited"]:
            self.state["limited"] = True
            self.notice("quota_exceeded", "Forwarding limited. Inspect the host logs.", "warn")

    def source(self, service, lines, start):
        seen = 0
        try:
            for second, line in lines:
                seen += 1
                if start <= second < self.now and (record := sanitize(service, line)):
                    self.add(service, second, record)
            if seen >= TAIL:
                self.limit()
            status = "connected"
        except FileNotFoundError:
            status = "pending"
        except (http.client.HTTPException, OSError, subprocess.SubprocessError, ValueError, KeyError):
            status = "unavailable"
        states = self.state.setdefault("sources", {})
        if states.get(service) != status:
            states[service] = status
            self.add(service, self.now, {
                "level": "info" if status == "connected" else "warn",
                "event": "source_" + status, "message": "Log source " + status,
            })

    def publish(self):
        self.state["until"] = self.now
        tmp = STATE.with_suffix(".new")
        with tmp.open("w") as out:
            json.dump(self.state, out)
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(STATE)
        if not self.payload:
            return
        if OUTPUT.exists() and OUTPUT.stat().st_size + len(self.payload) > 4_000_000:
            OUTPUT.replace(OUTPUT.with_suffix(".previous"))
        with OUTPUT.open("ab") as stream:
            stream.write(self.payload)


def collect(role, now):
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    # A cold start must not replay hours of production traffic.
    start = max(now - 300, state.get("until", now - 60))
    if start >= now:
        return
    batch = Batch(role, now, state)
    if state["used"] < HOURLY - RESERVE:
        for name, lines in sources(role, start, now):
            batch.source(name, lines, start)
    batch.publish()


if __name__ == "__main__":
    host = sys.argv[1]
    if host not in CONTAINERS:
        sys.exit("Expected api or data")
    while True:
        collect(host, int(time.time()) - 1)
        time.sleep(POLL)
