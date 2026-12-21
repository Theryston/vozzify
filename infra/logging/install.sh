#!/usr/bin/env bash
set -euo pipefail
umask 077
role=$1
[[ $role == api || $role == data ]]
[[ $EUID == 0 && "$(cat /etc/vozzify/role)" == "$role" ]]
exec 9>/run/vozzify-operation.lock
flock -n 9 || exit 1
root=/opt/vozzify-logs
state=/var/lib/vozzify-log-source
key=/etc/vozzify/logs.credentials
unit=vozzify-log-source.service
sed -i "s/@ROLE@/$role/g" "$unit" fluent-bit.conf
compose() { docker compose -p vozzify-logs -f compose.yaml "$@"; }
image=$(compose config --images)
[[ $image =~ ^cr\.fluentbit\.io/fluent/fluent-bit@sha256:[0-9a-f]{64}$ ]]
if ! docker image inspect "$image" >/dev/null 2>&1; then
  docker pull --quiet "$image"
fi
docker run --rm --network none --read-only --memory 48m --cap-drop ALL \
  -v "$PWD/fluent-bit.conf:/config/fluent-bit.conf:ro" \
  -v "$PWD/parser.conf:/config/parser.conf:ro" \
  "$image" -c /config/fluent-bit.conf --dry-run

install -d -m 700 "$root" "$state"
# Share only the sanitized files with the container's numeric GID. It need
# not exist in the host group database for directory inheritance to work.
install -d -g 65532 -m 2750 "$state/feed"
install -d -o 65532 -g 65532 -m 700 "$state/offsets"
source_changed=no
shipper_changed=no
for file in collect.py sanitize.py sources.py; do
  if ! cmp -s "$file" "$root/$file"; then
    install -m 600 "$file" "$root/$file"
    source_changed=yes
  fi
done
for file in fluent-bit.conf parser.conf compose.yaml; do
  if ! cmp -s "$file" "$root/$file"; then
    install -m 644 "$file" "$root/$file"
    shipper_changed=yes
  fi
done
if ! cmp -s credentials "$key"; then
  install -g 65532 -m 440 credentials "$key.new"
  mv "$key.new" "$key"
  shipper_changed=yes
fi
if ! cmp -s "$unit" "/etc/systemd/system/$unit"; then
  install -m 644 "$unit" /etc/systemd/system/
  systemctl daemon-reload
  source_changed=yes
fi
cd "$root"
systemctl enable "$unit"
if [[ $source_changed == yes ]]; then
  systemctl restart "$unit"
else
  systemctl start "$unit"
fi
flags=()
if [[ $shipper_changed == yes ]]; then flags+=(--force-recreate); fi
compose up --detach --wait --wait-timeout 60 "${flags[@]}" fluent-bit
systemctl is-active --quiet "$unit"
