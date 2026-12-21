#!/usr/bin/env bash
# Keep the analyst listener independent of the temporary desktop restore socket.
source /opt/vozzify/lib.sh
initialize data
client=$1
address=$(tailscale ip -4)
tailscale status --json | python3 -c '
import ipaddress, json, sys
network = ipaddress.ip_network("100.64.0.0/10")
client, address = sys.argv[1:]
status = json.load(sys.stdin)
if not all(ipaddress.IPv4Address(ip) in network for ip in (client, address)):
    raise SystemExit("Expected two Tailscale addresses")
if not any(client in p["TailscaleIPs"] and p["HostName"] == "server" and p["Online"]
           for p in status["Peer"].values()):
    raise SystemExit("Expected the online Metabase server")
' "$client" "$address"
test "$client" != "$(setting RESTORE_CLIENT_IP)"
current=$(setting METABASE_CLIENT_IP)
if [[ -n $current && $current != "$client" ]]; then
  fail "Review the previous Metabase network grant before changing clients"
fi
if [[ -z $current ]]; then
  printf '\nMETABASE_CLIENT_IP=%s\n' "$client" >> .env
fi
refresh_ingress
ufw allow in on tailscale0 from "$client" to "$address" port 5436 proto tcp
cat >/etc/systemd/system/vozzify-metabase.service <<UNIT
[Unit]
Description=Vozzify analytics via the Metabase Tailscale peer
After=tailscaled.service vozzify-ingress.service docker.service
Requires=vozzify-ingress.service
Wants=tailscaled.service
StartLimitIntervalSec=0

[Service]
Type=exec
DynamicUser=yes
NoNewPrivileges=yes
ProtectHome=yes
PrivateTmp=yes
RestrictAddressFamilies=AF_INET AF_UNIX
Restart=always
RestartSec=15
ExecStart=/usr/bin/socat TCP4-LISTEN:5436,bind=$address,reuseaddr,fork,range=$client/32,max-children=18 TCP4:$private_ip:5432

[Install]
WantedBy=multi-user.target
UNIT
chmod 644 /etc/systemd/system/vozzify-metabase.service
systemctl daemon-reload
systemctl enable --now vozzify-metabase.service
systemctl is-active --quiet vozzify-metabase.service
ss -H -lnt 'sport = :5436' | grep -Fq " $address:5436 "
