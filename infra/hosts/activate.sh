#!/usr/bin/env bash
source "$(dirname -- "$0")/lib.sh"
initialize api
python3 settings.py activate
mode=${1:-initial}
case "$mode" in
  initial) ;;
  release) [[ -e $state/activated ]] || fail "Run initial activation after restore first" ;;
  *) fail "Expected initial or release" ;;
esac
systemctl is-active --quiet vozzify-ingress.service || fail "Ingress policy inactive"
compose --profile runtime config --quiet
compose pull api

# Do not stream application errors into CI logs. Provider configuration and
# database errors can include sensitive details.
run_once() {
  local step=$1
  shift
  printf 'Running %s\n' "$step"
  compose run --rm --no-deps -T api node "$@" >/dev/null 2>&1 || fail "Failed: $step"
}

run_once migrations dist/database/migrate.js
if [[ $mode == initial && ! -e $state/activated ]]; then
  run_once 'Sonic index rebuild' dist/main.js --sync-sonic-index
fi
compose up --detach --wait --wait-timeout 180 api
check_ready || fail "API readiness check failed"
touch "$state/activated"
printf 'Private API is ready. Workers are active.\n'
