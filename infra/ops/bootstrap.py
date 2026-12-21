"""Bring fresh Lightsail machines to restore readiness and safely resume setup."""
import subprocess
import sys
import time

import release
import verify
from cloud import HOSTS, ROOT, aws, connection, remote


# Existing installations predate this command. Check their actual services
# rather than relying on a local success flag or rerunning the installer.
PROBE = r"""
state=/etc/vozzify
if [[ -e "$state/activated" || -e "$state/restored" || -e "$state/public" ]]; then
  echo protected
elif [[ ! -f "$state/role" || ! -f /opt/vozzify/.env ]] ||
     ! command -v docker >/dev/null || ! command -v tailscale >/dev/null; then
  echo install
  exit 0
fi
cd /opt/vozzify
source ./lib.sh
initialize "$expected"
if [[ "$role" == data ]]; then
  if [[ ! -f /etc/systemd/system/vozzify-backup.timer ]]; then echo install; fi
  if systemctl is-active --quiet vozzify-backup.timer &&
     systemctl is-enabled --quiet vozzify-backup.timer; then echo scheduled; fi
else
  api=$(compose --profile runtime ps -q api)
  cache=$(compose ps -aq web-redis)
  if [[ -n "$api" ]]; then echo protected; fi
  if [[ -z "$cache" ]]; then echo install; fi
  if [[ "$(setting API_IMAGE)" == "$image" ]] && docker image inspect "$image" >/dev/null 2>&1; then
    echo staged
  fi
fi
if tailscale status --json | python3 -c 'import json,sys; sys.exit(json.load(sys.stdin)["BackendState"] != "Running")'; then
  echo enrolled
fi
echo ready
"""


def _inspect(role, image):
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        state = aws("lightsail", "get-instance-state", "--instance-name", HOSTS[role])["state"]["name"]
        if state == "running":
            try:
                with connection(role, bootstrap=True) as ssh:
                    response = remote(ssh, f"expected={role}\nimage={image}\n" + PROBE,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      text=True, timeout=30)
                flags = set(response.stdout.splitlines())
                if "install" in flags and "protected" in flags:
                    raise SystemExit(f"Refusing to reinstall a protected {role} host")
                if not flags.intersection({"ready", "install"}):
                    raise SystemExit(f"Incomplete readiness check for {role}")
                return flags
            except subprocess.CalledProcessError as error:
                if error.returncode != 255 or error.cmd[0] != "ssh":
                    raise
            except subprocess.TimeoutExpired:
                # This probe is read-only. Never retry installer or release operations.
                pass
        elif state not in ("pending", "starting", "rebooting"):
            raise SystemExit(f"Unexpected {role} instance state: {state}")
        print(f"Waiting for {role} SSH readiness...", flush=True)
        time.sleep(5)
    raise SystemExit(f"Timed out waiting for {role}. Check the SSH source IP and host key.")


def _run(script, *args):
    subprocess.run([sys.executable, "-B", str(ROOT / "ops" / f"{script}.py"), *args], check=True)


def prepare(config: dict, image: str) -> None:
    if config["mode"] != "restore":
        raise SystemExit("Bootstrap requires restore mode")
    if release.pinned(image.partition("@")[2]) != image:
        raise SystemExit("Expected the pinned Vozzify API image")
    for role in HOSTS:
        verify.firewall(role, config)
    hosts = {role: _inspect(role, image) for role in HOSTS}
    missing = [role for role in HOSTS if "install" in hosts[role]]
    if missing:
        _run("provision", "all" if len(missing) == len(HOSTS) else missing[0])
        for role in missing:
            hosts[role] = _inspect(role, image)
            if "install" in hosts[role]:
                raise SystemExit(f"Incomplete installation on {role}")

    if config.get("webHosting", "cloudfront") == "cloudfront":
        _run("peer")
    if not hosts["api"].intersection({"protected", "staged"}):
        with connection("api") as ssh:
            release.stage(ssh, image)
    for role in HOSTS:
        if "enrolled" not in hosts[role]:
            _run("tailnet", role)
    flags = [] if "scheduled" in hosts["data"] else ["--enable-backups"]
    _run("verify", *flags)
