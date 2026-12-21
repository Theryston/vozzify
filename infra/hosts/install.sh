#!/usr/bin/env bash
source "$(dirname -- "$0")/lib.sh"
initialize
[[ $(. /etc/os-release && echo "$VERSION_ID") == 24.04 ]] || fail "Expected Ubuntu 24.04"
[[ $(dpkg --print-architecture) == amd64 ]] || fail "Expected x86-64"
export DEBIAN_FRONTEND=noninteractive

# Use a dedicated swap file. Leave any operator-provided swap in place.
if ! swapon --noheadings --show=NAME | grep -q .; then
  if [[ ! -f /vozzify.swap ]]; then
    fallocate -l 2G /vozzify.swap
    chmod 600 /vozzify.swap
    mkswap /vozzify.swap
  fi
  swapon /vozzify.swap
fi
if [[ -f /vozzify.swap ]] && ! grep -q '^/vozzify.swap ' /etc/fstab; then
  echo '/vozzify.swap none swap sw 0 0' >>/etc/fstab
fi
printf 'vm.overcommit_memory=1\nvm.swappiness=10\n' >/etc/sysctl.d/80-vozzify.conf
sysctl -q -p /etc/sysctl.d/80-vozzify.conf

apt-get -o Acquire::Retries=3 update -qq
apt-get install -y -qq --no-install-recommends ca-certificates curl python3 ufw nftables socat unzip gpg
if [[ $role == data ]] && ! command -v aws >/dev/null; then
  # Noble does not include awscli. Verify the vendor signature before install.
  (
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    cd "$work"
    export GNUPGHOME=$work
    url=https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip
    curl -fsSL --retry 3 "$url" -o cli.zip
    curl -fsSL --retry 3 "$url.sig" -o cli.zip.sig
    curl -fsSL --retry 3 https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.md -o guide
    awk '{ sub(/^[[:space:]]+/, "") } /BEGIN PGP PUBLIC KEY BLOCK/ { key=1 } key { print } /END PGP PUBLIC KEY BLOCK/ { exit }' guide | gpg --batch --import
    gpg --batch --status-fd 1 --verify cli.zip.sig cli.zip >status
    grep -q '^\[GNUPG:\] VALIDSIG FB5DB77FD5C118B80511ADA8A6310ACC4672475C ' status
    unzip -q cli.zip
    ./aws/install
  )
fi
if [[ $role == data ]]; then
  aws --version | grep -q '^aws-cli/2\.' || fail "AWS CLI v2 required"
fi
if [[ ! -f /usr/share/keyrings/tailscale-archive-keyring.gpg ]]; then
  curl -fsSL --retry 3 https://pkgs.tailscale.com/stable/ubuntu/noble.noarmor.gpg \
    -o /usr/share/keyrings/tailscale-archive-keyring.gpg.new
  chmod 644 /usr/share/keyrings/tailscale-archive-keyring.gpg.new
  mv /usr/share/keyrings/tailscale-archive-keyring.gpg{.new,}
fi
echo 'deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/ubuntu noble main' \
  >/etc/apt/sources.list.d/tailscale.list
chmod 644 /etc/apt/sources.list.d/tailscale.list
apt-get -o Acquire::Retries=3 update -qq

# Lightsail restricts public SSH by source. Do not reset unrelated UFW rules.
ufw allow 22/tcp
ufw default deny incoming
ufw default allow outgoing
ufw --force enable

# Docker's DNAT occurs before UFW's INPUT chain. Install an earlier ingress
# filter, and make a failed load prevent Docker from publishing ports on boot.
install -d /etc/systemd/system/docker.service.d
cat >/etc/systemd/system/vozzify-ingress.service <<'UNIT'
[Unit]
Description=Vozzify pre-DNAT ingress policy
After=nftables.service ufw.service
Before=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/vozzify/ingress.nft
ExecReload=/usr/sbin/nft -f /etc/vozzify/ingress.nft

[Install]
WantedBy=multi-user.target
UNIT
cat >/etc/systemd/system/docker.service.d/vozzify.conf <<'UNIT'
[Unit]
Requires=vozzify-ingress.service
After=vozzify-ingress.service
UNIT
chmod 644 /etc/systemd/system/{vozzify-ingress.service,docker.service.d/vozzify.conf}
systemctl daemon-reload
refresh_ingress
systemctl enable vozzify-ingress.service

apt-get install -y -qq --no-install-recommends docker.io docker-compose-v2 tailscale
systemctl enable --now docker.service tailscaled.service
compose config --quiet
if [[ $role == data ]]; then
  compose up --detach --wait --wait-timeout 150 postgres redis sonic
  python3 - <<'PY'
from pathlib import Path
import socket
import time
from settings import read_env

values = read_env(Path('.env'))
for attempt in range(30):
    try:
        with socket.create_connection((values['PRIVATE_IP'], 1491), timeout=2) as channel:
            reader = channel.makefile('rb')
            if reader.readline().startswith(b'CONNECTED'):
                channel.sendall(f"START search {values['SONIC_PASSWORD']}\r\n".encode())
                if reader.readline().startswith(b'STARTED'):
                    break
    except OSError:
        pass
    time.sleep(1)
else:
    raise SystemExit('Sonic did not accept the search channel')
PY
else
  # Atomic file updates change the bind-mounted Redis config's inode.
  compose up --detach --force-recreate --wait --wait-timeout 90 web-redis
fi
printf 'Prepared %s host. No API or public proxy was started by this installer.\n' "$role"
