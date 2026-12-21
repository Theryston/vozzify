"""Stage a digest without running the API. Activation is a separate operation."""
import argparse
import os
import re
import subprocess
from pathlib import Path

from cloud import ROOT, connection, remote, settings

IMAGE = "ghcr.io/theryston/vozzify/api"


def pinned(reference):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", reference):
        raise ValueError("Use an immutable API image digest")
    return f"{IMAGE}@{reference}"


def validate_env(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise SystemExit("Expected a private regular file (mode 0600)")
    template = (ROOT / "hosts/integrations.env.example").read_text()
    allowed = set(re.findall(r"^([A-Z_0-9]+)=", template, re.M))
    required = set(re.findall(r"^([A-Z_0-9]+)=", template.split("# Include the R2")[0], re.M))
    seen = set()
    body = path.read_text()
    for line in body.splitlines():
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        if key not in allowed or key in seen or not value.strip() or value.startswith(("$", "{{")):
            raise SystemExit("Unexpected, empty or unresolved integration setting")
        seen.add(key)
    if required - seen:
        raise SystemExit("Missing integration settings: " + ", ".join(sorted(required-seen)))
    return body.encode()


def stage(ssh, image):
    remote(ssh, f"""
        cd /opt/vozzify
        source ./lib.sh
        initialize api
        docker pull --quiet {image}
        docker run --rm --network none --entrypoint sh {image} -ec '
          test -f dist/database/migrate.js && test -f dist/main.js
          ffmpeg -version > /dev/null
          node -e "require(\\"sharp\\")"
        '
        sed '/^API_IMAGE=/d' .env >.env.new
        echo API_IMAGE={image} >>.env.new
        chmod 600 .env.new
        mv .env.new .env
        echo "Staged API, checked FFmpeg, Sharp and migrations"
    """, stdin=subprocess.DEVNULL)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["stage", "activate", "release", "public"])
    parser.add_argument("--digest")
    parser.add_argument("--integrations", type=Path)
    parser.add_argument("--old-writers-stopped", action="store_true")
    args = parser.parse_args()
    config = settings()
    if args.action != "stage" and config["mode"] not in ("preview", "public"):
        parser.error("Activation requires preview or public mode")
    if args.action == "public" and config["mode"] != "public":
        parser.error("Explicit public mode required")
    if args.action == "activate":
        if not args.old_writers_stopped:
            parser.error("Confirm old workers, pending jobs and final writes are reconciled")
        with connection("data") as ssh:
            remote(ssh, "test -f /etc/vozzify/restored && systemctl is-active --quiet vozzify-backup.timer")
    if args.action == "stage":
        if not args.digest:
            parser.error("Missing --digest")
        image = pinned(args.digest)
        values = validate_env(args.integrations) if args.integrations else None
    with connection("api") as ssh:
        if args.action == "stage":
            stage(ssh, image)
            if values:
                remote(ssh, """
                  cd /opt/vozzify
                  source ./lib.sh
                  initialize api
                  cat > integrations.env.new
                  chmod 600 integrations.env.new
                  mv integrations.env.new integrations.env
                """, input=values)
        else:
            commands = {"activate": "activate.sh", "release": "activate.sh release", "public": "public.sh"}
            remote(ssh, """
              if test -e /etc/vozzify/restore-review; then
                echo "Reconcile the restore and resume via nub run aws:deploy" >&2
                exit 1
              fi
              cd /opt/vozzify
              bash """ + commands[args.action])


if __name__ == "__main__":
    main()
