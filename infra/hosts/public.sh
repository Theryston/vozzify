#!/usr/bin/env bash
source "$(dirname -- "$0")/lib.sh"
initialize api
[[ -e $state/activated ]] && check_ready || fail "API activation required"
compose pull caddy
compose run --rm --no-deps -T caddy caddy validate --config /etc/caddy/Caddyfile
touch "$state/public"
refresh_ingress
ufw allow 80/tcp
ufw allow 443/tcp
compose up --detach --wait caddy
printf 'Caddy started. Verify the public DNS record, TLS and /v1/health/ready.\n'
