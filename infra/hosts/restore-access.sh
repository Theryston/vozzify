#!/usr/bin/env bash
source "$(dirname -- "$0")/lib.sh"
initialize data
client=$(setting RESTORE_CLIENT_IP)
unit=vozzify-restore.service
case ${1:-} in
  enable)
    [[ -n $client ]] || fail "Set RESTORE_CLIENT_IP in .env and rerun install.sh first"
    address=$(tailscale ip -4) || fail "Authenticate Tailscale first"
    systemctl is-active --quiet vozzify-ingress.service || fail "Ingress policy inactive"
    if systemctl is-active --quiet "$unit"; then
      systemctl stop "$unit"
    fi
    # A transient socket binds only the tailnet address. No Postgres restart
    # or public listener, and access disappears on reboot or after six hours.
    systemd-run --unit="$unit" --collect --property=RuntimeMaxSec=6h \
      --property=DynamicUser=yes --property=NoNewPrivileges=yes \
      --property=Type=exec /usr/bin/socat \
      "TCP4-LISTEN:5432,bind=$address,reuseaddr,fork,range=$client/32" \
      "TCP4:$private_ip:5432"
    ufw allow in on tailscale0 from "$client" to any port 5432 proto tcp
    printf 'PostgreSQL restore endpoint %s:5432 enabled for six hours.\n' "$address"
    ;;
  disable)
    if systemctl is-active --quiet "$unit"; then
      systemctl stop "$unit"
    fi
    if [[ -n $client ]]; then
      ufw --force delete allow in on tailscale0 from "$client" to any port 5432 proto tcp
    fi
    ;;
  *) fail "Expected enable or disable" ;;
esac
