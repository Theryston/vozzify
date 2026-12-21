#!/usr/bin/env bash
set -euo pipefail
set +x
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
state=/etc/vozzify

fail() {
  printf '%s\n' "$*" >&2
  exit 1
}

setting() {
  sed -n "s/^$1=//p" .env
}

initialize() {
  [[ $EUID == 0 && $PWD == /opt/vozzify ]] || fail "Run as root from /opt/vozzify"
  exec 9>/run/vozzify-operation.lock
  flock -n 9 || fail "Another host operation is running"
  python3 settings.py validate
  role=$(setting HOST_ROLE)
  [[ ${1:-$role} == "$role" ]] || fail "Unexpected host role"
  private_ip=$(setting PRIVATE_IP)
  ip -4 -o addr show | grep -Fq " $private_ip/" || fail "PRIVATE_IP is not assigned"
}

compose() {
  env -i PATH="$PATH" HOME=/root docker compose --env-file .env -f "$role.yaml" "$@"
}

check_ready() {
  curl --noproxy '*' --silent --fail --max-time 5 \
    "http://$private_ip:3333/v1/health/ready" >/dev/null
}

refresh_ingress() {
  python3 settings.py prepare
  nft -c -f "$state/ingress.nft"
  systemctl reload-or-restart vozzify-ingress.service
}
