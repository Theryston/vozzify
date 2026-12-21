"""Serialize local operations and keep sensitive operator files out of Git."""
import fcntl
import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager

from cloud import ROOT

LOCAL = ROOT / ".local"
PENDING = LOCAL / "shutdown.json"


@contextmanager
def exclusive(action):
    if not (LOCAL / "settings.json").is_file():
        raise SystemExit("Set up infra/.local/settings.json first. See infra/README.md.")
    with (LOCAL / "operation.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another AWS operation is running") from None
        if action != "down" and PENDING.exists():
            raise SystemExit("Shutdown incomplete. Resume with nub run aws:down first.")
        yield


def write_json(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def confirm(prompt, expected):
    if not sys.stdin.isatty():
        raise SystemExit("An interactive terminal is required for confirmation")
    print(prompt, flush=True)
    try:
        if input(f"Type {expected} to proceed: ") == expected:
            return
    except EOFError:
        pass
    raise SystemExit("Cancelled")


def sst(command, action=None):
    env = os.environ.copy()
    env.pop("VOZZIFY_SST_ACTION", None)
    if action:
        env["VOZZIFY_SST_ACTION"] = action
    subprocess.run([str(ROOT / "sst"), command], check=True, cwd=ROOT, env=env)
