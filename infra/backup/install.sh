#!/usr/bin/env bash
set -euo pipefail

cd /opt/vozzify/backup
test -f backup.py
test -f drill.py
for file in vozzify-backup.service vozzify-backup.timer; do
  install -o root -g root -m 0644 "$file" "/etc/systemd/system/$file"
done
systemctl daemon-reload
# Reconcile the schedule on upgrades without starting a paused backup.
if systemctl is-active --quiet vozzify-backup.timer; then
  systemctl restart vozzify-backup.timer
fi
