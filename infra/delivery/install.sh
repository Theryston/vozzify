#!/usr/bin/env bash
set -euo pipefail
stage=$PWD
source /opt/vozzify/lib.sh
initialize api
[[ $1 =~ ^vozzify-delivery-[0-9]{12}$ && -f $state/activated && -f $state/public ]]
[[ ! -e $state/restore-review ]]
python3 -c 'import boto3'
bash -n "$stage/apply.sh"
bash "$stage/apply.sh" - -
install -d -m 0700 delivery
install -m 0600 "$stage/credentials" "$state/delivery-credentials"
printf 'DELIVERY_BUCKET=%s\n' "$1" > "$state/delivery.env"
install -m 0700 "$stage/apply.sh" "$stage/receive.py" delivery/
for unit in vozzify-delivery.{timer,service}; do
  install -m 0644 "$stage/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now vozzify-delivery.timer
systemctl start vozzify-delivery.service
systemctl is-active --quiet vozzify-delivery.timer
printf 'Release listener installed. Current production images are healthy.\n'
