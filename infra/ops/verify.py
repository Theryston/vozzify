"""Check service readiness without migrating the production database."""
import argparse
import ipaddress
from cloud import aws, connection, outputs, remote, settings, HOSTS, ROOT


def firewall(role, config):
    ports = aws("lightsail", "get-instance-port-states",
                "--instance-name", HOSTS[role])["portStates"]
    exposed = [p for p in ports if p["state"] == "open"]
    allowed = [22, 80, 443] if role == "api" and config["mode"] == "public" else [22]
    if sorted(p["fromPort"] for p in exposed) != allowed:
        raise SystemExit(f"Unexpected Lightsail public firewall on {role}")
    for port in exposed:
        sources = ([config["sshIp"] + "/32"] if port["fromPort"] == 22 else
                   (ROOT / "cloudflare-ips-v4.txt").read_text().split())
        if (port["fromPort"] != port["toPort"] or port["protocol"] != "tcp"
                or port.get("ipv6Cidrs") or port.get("cidrListAliases")
                or not sources or "0.0.0.0/0" in sources
                or sorted(port.get("cidrs") or []) != sorted(sources)):
            raise SystemExit(f"Unexpected source range on {role}")
    print(f"{role} public TCP ports {allowed}, SSH restricted to operator", flush=True)


CHECK = """
cd /opt/vozzify
source ./lib.sh
initialize
systemctl is-active --quiet vozzify-ingress.service
nft list table inet vozzify | grep -F 'tailscale*'
tailscale ip -4
compose ps --format '{{.Service}} {{.State}} {{.Health}}'
check_container() {
  local status
  status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$(compose --profile '*' ps -q "$1")")
  [[ $status == "$2" ]] || { echo "Unexpected service status: $1" >&2; exit 1; }
}
if [[ $role == data ]]; then
  check_container postgres healthy
  check_container redis healthy
  check_container sonic running
  systemctl is-active --quiet vozzify-backup.timer
else
  check_container web-redis healthy
fi
free -m
df -h /
if [[ $role == data ]]; then
  compose exec -T postgres psql -XAt -U vozzify -d vozzify -v ON_ERROR_STOP=1 \
    -c "SELECT current_database(),current_setting('server_version'),count(*) FROM pg_tables WHERE schemaname='public'"
  systemctl list-timers vozzify-backup.timer --no-pager
fi
"""


def readiness(role, config):
    if role != "api" or config["mode"] != "public":
        return CHECK
    checks = ["check_container api healthy", "check_container caddy running", "check_ready"]
    if config.get("webHosting") == "lightsail":
        checks.append("check_container web healthy")
    return CHECK + "\n".join(checks) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enable-backups", action="store_true")
    parser.add_argument("--enable-access", action="store_true")
    args = parser.parse_args()
    config = settings()
    stack = outputs()
    for role in HOSTS:
        firewall(role, config)
        with connection(role) as ssh:
            if role == "data":
                if args.enable_backups:
                    remote(ssh, "cd /opt/vozzify && bash backup/enable-backups.sh")
                if args.enable_access:
                    remote(ssh, "cd /opt/vozzify && bash restore-access.sh enable")
            else:
                data = ipaddress.IPv4Address(stack["dataIp"])
                for port in [5432, 6379, 1491]:
                    remote(ssh, f"timeout 5 bash -c 'exec 3<>/dev/tcp/{data}/{port}'")
                print("API can reach Postgres, Redis and Sonic privately", flush=True)
            remote(ssh, readiness(role, config))
    items = aws("s3api", "list-objects-v2", "--bucket", stack["bucket"], "--prefix", "hourly/")
    if not items.get("Contents"):
        raise SystemExit("No hourly backup found")
    latest = max(items["Contents"], key=lambda obj: obj["LastModified"])
    head = aws("s3api", "head-object", "--bucket", stack["bucket"], "--key", latest["Key"],
               "--checksum-mode", "ENABLED")
    if not head.get("ChecksumSHA256") or head["ServerSideEncryption"] != "AES256":
        raise SystemExit("Backup checksum or encryption missing")
    print(f"Latest verified archive {latest['Key']} ({latest['Size']} bytes)")
    subs = aws("sns", "list-subscriptions-by-topic", "--topic-arn", stack["topic"])
    for sub in subs["Subscriptions"]:
        if sub["Endpoint"] == config["alerts"]:
            pending = sub["SubscriptionArn"] == "PendingConfirmation"
            print("Backup email confirmation pending" if pending else "Backup subscription confirmed")
            return
    raise SystemExit("Missing backup email subscription")


if __name__ == "__main__":
    main()
