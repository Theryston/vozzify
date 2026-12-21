#!/usr/bin/env bash
# The caller holds /run/vozzify-operation.lock through acknowledgement.
# Never relay Docker, database or application output to the release channel.
set -euo pipefail
set +x
exec >/dev/null 2>&1
source /opt/vozzify/lib.sh
trap 'exit 1' ERR
[[ $(id -u) == 0 && $PWD == /opt/vozzify && $# == 2 ]] || exit 1
[[ -f $state/activated && -f $state/public && ! -e $state/restore-review ]] || exit 1
python3 settings.py activate
role=$(setting HOST_ROLE)
private_ip=$(setting PRIVATE_IP)
[[ $role == api && $(cat "$state/role") == api ]] || exit 1
ip -4 -o addr show | grep -Fq " $private_ip/"
systemctl is-active --quiet vozzify-ingress.service

registry=ghcr.io/theryston/vozzify
digest='^sha256:[a-f0-9]{64}$'
select_image() {
  local base="$registry/$1@" old=$2 requested=$3
  [[ $old == "$base"* && ${old#"$base"} =~ $digest ]] || exit 1
  if [[ $requested == - ]]; then
    printf '%s' "$old"
  else
    [[ $requested =~ $digest ]] || exit 1
    printf '%s%s' "$base" "$requested"
  fi
}

old_api=$(setting API_IMAGE)
old_web=$(setting WEB_IMAGE)
api=$(select_image api "$old_api" "$1")
web=$(select_image web "$old_web" "$2")

# Compare image IDs. A digest string alone cannot prove which image is running.
healthy() {
  local id expected observed
  id=$(compose --profile '*' ps -q "$1") || return 1
  [[ -n $id ]] || return 1
  expected=$(docker image inspect --format '{{.Id}}' "$2") || return 1
  observed=$(docker inspect --format '{{.Image}} {{.State.Status}} {{.State.Health.Status}}' "$id") || return 1
  [[ $expected =~ $digest && $observed == "$expected running healthy" ]]
}

verify() {
  healthy api "$1" && healthy web "$2" && check_ready &&
    compose --profile web exec -T web node -e '
      (async () => {
        for (const url of ["http://api:3333/v1/health/ready","http://127.0.0.1:3000/pt-BR"]) {
          const res = await fetch(url, { signal: AbortSignal.timeout(20000) });
          if (!res.ok || !(await res.text()).length) process.exit(1);
        }
      })()'
}

# .env remains the known-good release until both containers pass verification.
# A second --env-file overrides the first one only for the candidate.
up() {
  local service=$1
  shift
  compose "$@" --profile '*' up --detach --no-deps --pull never --wait --wait-timeout 180 "$service"
}

changed_api=false
changed_web=false
finish() {
  local code=$?
  trap - EXIT ERR HUP INT TERM
  if [[ -f $candidate ]]; then
    rm -f -- "$candidate" || code=1
    if $changed_api || $changed_web; then
      code=1
      # Database migrations must be backward-compatible with the old API.
      if $changed_api; then up api || code=2; fi
      if $changed_web; then up web || code=2; fi
      verify "$old_api" "$old_web" || code=2
    fi
  fi
  exit "$code"
}

verify "$old_api" "$old_web"
if [[ $api == "$old_api" && $web == "$old_web" ]]; then exit 0; fi
# Download sequentially before any restart. Never prune unrelated Docker data.
space() { df -Pk /var/lib/docker | awk 'END {exit !($4 >= 1048576)}'; }
space
if [[ $api != "$old_api" ]]; then docker pull --quiet "$api"; fi
if [[ $web != "$old_web" ]]; then docker pull --quiet "$web"; fi
space
candidate=$(mktemp .env.delivery.XXXXXXXX)
trap finish EXIT
trap 'exit 1' HUP INT TERM
sed -e "s|^API_IMAGE=.*|API_IMAGE=$api|" -e "s|^WEB_IMAGE=.*|WEB_IMAGE=$web|" .env >"$candidate"
compose --env-file "$candidate" --profile '*' config --quiet
if [[ $api != "$old_api" ]]; then
  compose --env-file "$candidate" --profile runtime run --rm --no-deps -T api node dist/database/migrate.js
  changed_api=true
  up api --env-file "$candidate"
  healthy api "$api"
  check_ready
fi
if [[ $web != "$old_web" ]]; then
  changed_web=true
  up web --env-file "$candidate"
fi
verify "$api" "$web"
mv -- "$candidate" .env
