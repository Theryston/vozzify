# Lightsail hosts

Use the [deployment runbook](../README.md) for normal operation. Its
provisioner copies these files to `/opt/vozzify` on each Ubuntu 24.04
x86-64 host. The notes below explain the underlying manual steps.
Keep the directory root-owned. The Lightsail firewall
must restrict SSH to the operator's IPv4 /32 and leave HTTP and HTTPS closed
until cutover. The host adds UFW and an nftables policy before Docker DNAT.
Do not flush the host ruleset while Docker is running.

## Prepare

Supply `/opt/vozzify/.env` as root with mode 0600. Use one literal
`KEY=value` per line, with no quotes. Both hosts need these values.

- `HOST_ROLE` is `api` or `data`. `API_IP` and `DATA_IP` are the private
  Lightsail IPv4 addresses. `PRIVATE_IP` is the address of this host.
- `POSTGRES_USER` and `POSTGRES_DB` are both `vozzify`.
- `POSTGRES_PASSWORD`, `REDIS_PASSWORD` and `SONIC_PASSWORD` must agree
  between hosts. Use independent random 32-byte values encoded as hex.
  Changing these values after initialization requires an explicit rotation
  of the running services and database account.
- The API host also needs `VPC_CIDR` for the optional Lambda path,
  `WEB_REDIS_PASSWORD` and `REVALIDATE_SECRET`. Use the same credentials
  on the web. The Lightsail web profile uses the Docker hostnames `api`
  and `web-redis`. Pin `WEB_IMAGE` with an immutable GHCR digest.
- For a restore over Tailscale, set `RESTORE_CLIENT_IP` on the data host
  to the operator device's Tailscale IPv4 address.

Run `sudo bash /opt/vozzify/install.sh` on each host. It installs the
system packages, reserves 2 GiB of swap when absent, and leaves Tailscale
authentication to the operator. Repeating it keeps existing volumes.
The data host starts PostgreSQL 17, Redis 8 for queues and Sonic. Only the
API host's private IP can access ports 5432, 6379 and 1491 respectively.
The API host starts just the web Redis cache with a 96 MiB limit. Only the configured VPC can
reach 6380 and the future API on 3333. Web access requires a private route.

## Restore and deploy

1. Authenticate Tailscale on the data host. After setting
   `RESTORE_CLIENT_IP` and running the installer, run
   `sudo bash /opt/vozzify/restore-access.sh enable`. The temporary listener
   accepts that device on the data host's tailnet address, port 5432. Supply
   credentials through a protected PostgreSQL password file. Run
   `sudo bash /opt/vozzify/restore-access.sh disable` as soon as the restore
   finishes. The listener also stops after six hours or a reboot.
2. Verify the restored database and arrange a consistent handoff of pending
   jobs and existing writers. Keep backups until rollback is ruled out.
   Follow the separate backup instructions on the data host.
3. On the API host, pin `API_IMAGE` in `.env` to
   `ghcr.io/theryston/vozzify/api@sha256:<digest>`. Configure GHCR read access
   for root if needed. Supply `integrations.env` with mode 0600 using the
   example. Omit unused optional settings entirely. Preserve the original
   auth secret, provider credentials and production object-storage URLs.
4. Only when workers may process **real jobs**, run
   `sudo bash /opt/vozzify/activate.sh`. This runs migrations, rebuilds the
   Sonic index once, starts the API and its embedded workers, and checks
   readiness privately. A worker can send email, process media or contact
   other production services even before public HTTPS goes live.
5. Use the operator deploy command to start the web profile and add its
   Caddy configuration. Keep both domains proxied to the API static IP,
   permit TCP 80 and 443 only from Cloudflare in Lightsail, and run
   `sudo bash /opt/vozzify/public.sh`
   to start Caddy. Verify TLS and `/v1/health/ready` externally. If cutover
   fails, close the Lightsail ports again before restoring the old route.
6. For later releases, atomically replace the image digest in `.env` and
   run `sudo bash /opt/vozzify/activate.sh release`. A release rechecks
   readiness and does not reindex. Avoid deploying a new image during a
   restore. Rolling back an image requires a compatible schema.

Run `python3 -B infra/hosts/test_hosts.py -v` from the repository root for
offline tests. They check Bash syntax, private inputs, firewall generation
and Compose profiles using `docker compose config` with fixtures. Test the
actual host firewall, service startup, restore and network paths separately.
