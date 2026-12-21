#!/usr/bin/env bash
set -euo pipefail

if [[ "$(stat -c '%u:%a' /etc/vozzify/backup.env)" != "0:600" ]]; then
  echo 'Expected /etc/vozzify/backup.env owned by root with mode 0600' >&2
  exit 1
fi

# Demand one verified upload before committing to the recurring schedule.
systemctl start vozzify-backup.service
systemctl enable --now vozzify-backup.timer
