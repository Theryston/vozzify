"""Single-command AWS operations for the Vozzify production stage."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

import bootstrap
import control
import install_delivery
import log_hosts
import release
import shutdown
import web_host
from cloud import ROOT, connection, outputs, remote, settings

PLANS = {
    "up": "Provision the protected stack, prepare both hosts, enroll Tailscale and verify backups. "
          "In public mode verify the running installation. Never start workers.",
    "deploy": "Release the published API and web images on Lightsail, or build web for CloudFront. "
              "Restore mode only stages the API. Activation requires a restored database.",
    "down": "Ask for confirmation, pause writes, verify retained PostgreSQL and Redis archives in S3, "
            "then remove web, monitoring, both machines and the static IP. Keep the backup bucket, "
            "credentials, budget, notification topic, shared networking and SST state. Do not edit DNS.",
}


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action, plan in PLANS.items():
        command = commands.add_parser(action, help=plan, description=plan)
        command.add_argument("--dry-run", action="store_true", help="Print the workflow without AWS access")
        if action == "deploy":
            command.add_argument("--digest", help="Specific sha256 digest instead of the latest published API")
            command.add_argument("--web-digest", help="Specific sha256 digest for the Lightsail web image")
            command.add_argument("--integrations", type=Path, help="Private file with integration values")
    return parser.parse_args()


def published_image():
    digest = subprocess.check_output([
        "docker", "buildx", "imagetools", "inspect", release.IMAGE + ":latest",
        "--format", "{{.Manifest.Digest}}",
    ], text=True).strip()
    return release.pinned(digest)


def remember_image(config, image):
    if config.get("image") != image:
        control.write_json(control.LOCAL / "settings.json", config | {"image": image})


def run(script, *args):
    subprocess.run([sys.executable, "-B", str(ROOT / "ops" / f"{script}.py"), *args], check=True)


def up(config):
    if config["mode"] != "restore":
        run("verify")
        print("The application stack already exists. Use aws:deploy to update it.")
        return
    image = config.get("image") or published_image()
    if release.pinned(image.partition("@")[2]) != image:
        raise SystemExit("Unexpected API image")
    prior = ROOT / ".sst/outputs.json"
    if prior.exists() and outputs().get("web"):
        raise SystemExit("A web deployment exists. Check the configured mode before running aws:up.")
    control.sst("deploy")
    bootstrap.prepare(config, image)
    remember_image(config, image)
    print("Hosts verified. When ready, run nub run aws:restore /path/to/vozzify.dump.")


def release_mode(config):
    with connection("api") as ssh:
        state = remote(ssh, """
          if test -f /etc/vozzify/restore-review; then
            printf 'review-'
            cat /etc/vozzify/restore-review
          elif test -f /etc/vozzify/activated; then echo active; else echo staged; fi
        """, stdout=subprocess.PIPE, text=True).stdout.strip()
    if state not in ("staged", "active") and not re.fullmatch(r"review-[a-f0-9]{32}", state):
        raise SystemExit("Unrecognized API state")
    if config["mode"] == "restore":
        if state != "staged":
            raise SystemExit("An active API requires preview or public mode")
        return "stage"
    with connection("data") as ssh:
        remote(ssh, "test -f /etc/vozzify/restored && systemctl is-active --quiet vozzify-backup.timer")
    if state == "active":
        return "release"
    if state.startswith("review-"):
        control.confirm(
            "Confirm the restored database, verified backup, reconciled BullMQ jobs and external "
            "caches. Clear the web-only Redis cache, rebuild Sonic and resume real workers.",
            "RESUME vozzify/production",
        )
        return state
    control.confirm(
        "Starting real workers can send email and process media. Confirm the restore, "
        "the final backup and that all old writers have stopped and pending jobs are reconciled.",
        "ACTIVATE vozzify/production",
    )
    return "activate"


def resume(review):
    # Check the review ID again after the web build. A second restore
    # requires a new decision, even on a different operator computer.
    if not re.fullmatch(r"review-[a-f0-9]{32}", review):
        raise SystemExit("Missing restore review ID")
    with connection("api") as ssh:
        remote(ssh, f"expected={review[7:]}\n" + r"""
          source /opt/vozzify/lib.sh
          initialize api
          test -f "$state/activated"
          test "$(cat "$state/restore-review")" = "$expected"
          systemctl is-active --quiet vozzify-ingress.service
          python3 settings.py activate
          compose --profile runtime config --quiet
          compose run --rm --no-deps -T api node dist/database/migrate.js >/dev/null 2>&1
          compose run --rm --no-deps -T api node dist/main.js --sync-sonic-index >/dev/null 2>&1
          compose exec -T web-redis sh -ec '
            export REDISCLI_AUTH=$(sed -n "s/^requirepass //p" /run/secrets/redis.conf)
            redis-cli --raw CONFIG GET maxmemory-policy | grep -qx volatile-lru
            redis-cli FLUSHDB ASYNC | grep -qx OK
          '
          compose up --detach --wait --wait-timeout 180 api
          check_ready
          mv "$state/restore-review" "$state/restore-reviewed"
        """, stdin=subprocess.DEVNULL)


def deploy(config, args):
    if not (ROOT / ".sst/outputs.json").exists() or not outputs().get("apiIp"):
        raise SystemExit("Run nub run aws:up before deploying")
    image = release.pinned(args.digest) if args.digest else published_image()
    print(f"Selected {image}", flush=True)
    flags = []
    if args.integrations:
        release.validate_env(args.integrations)
        flags = ["--integrations", str(args.integrations.resolve())]
    mode = release_mode(config)
    hosted = config.get("webHosting") == "lightsail" and mode != "stage"
    if args.web_digest and not hosted:
        raise SystemExit("--web-digest requires a Lightsail web release")
    if hosted:
        web = web_host.pinned(args.web_digest) if args.web_digest else web_host.published_image()
        print(f"Selected {web}", flush=True)
    if mode == "stage":
        control.sst("diff", "web-plan")
    else:
        control.sst("diff")
    run("release", "stage", "--digest", image.split("@")[1], *flags)
    remember_image(config, image)
    if mode == "stage":
        print("Restore mode. API staged. No workers started or web published.")
        return
    if mode.startswith("review-"):
        resume(mode)
    else:
        run("release", mode, *(["--old-writers-stopped"] if mode == "activate" else []))
    control.sst("deploy")
    if hosted:
        with connection("api") as ssh:
            web_host.start(ssh, web)
            web_host.proxy(ssh)
        control.write_json(control.LOCAL / "settings.json", config | {"image": image, "webImage": web})
    if config["mode"] == "public":
        run("release", "public")
    run("verify")


def main():
    os.umask(0o077)
    args = arguments()
    if args.dry_run:
        print(f"Dry run, no changes. {PLANS[args.action]}")
        return
    with control.exclusive(args.action):
        config = settings()
        if config["mode"] not in ("restore", "public"):
            raise SystemExit("Unknown operation mode")
        if not (ROOT / ".sst/platform/config.d.ts").is_file():
            control.sst("install")
        if args.action == "up":
            up(config)
            if config["mode"] == "restore":
                log_hosts.reconcile("all")
        elif args.action == "deploy":
            deploy(config, args)
            if config["mode"] == "public":
                log_hosts.reconcile("all")
                if config.get("webHosting") == "lightsail":
                    install_delivery.reconcile()
        else:
            shutdown.down(config)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"Operation failed (exit {error.returncode}). Check the last step before retrying.")
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f"AWS operation stopped: {error}")
    except KeyboardInterrupt:
        sys.exit("Interrupted. Check the deployment status before retrying.")
