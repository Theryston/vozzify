"""Interactive machine enrollment without storing reusable Tailscale keys."""
import argparse
import subprocess
from cloud import ROOT, HOSTS, connection, remote, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=HOSTS)
    args = parser.parse_args()
    settings()
    with connection(args.role) as ssh:
        remote(ssh, """
            cd /opt/vozzify
            source ./lib.sh
            initialize
            cat > settings.py.new
            mv settings.py.new settings.py
            refresh_ingress
        """, input=(ROOT / "hosts/settings.py").read_bytes())
        shield = "true" if args.role == "api" else "false"
        command = (f"tailscale up --timeout=10m --hostname=vozzify-{args.role} "
                   f"--shields-up={shield} --accept-dns=false --accept-routes=false "
                   "--ssh=false && tailscale ip -4")
        remote(ssh, command, stdin=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
