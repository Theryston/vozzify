"""Release the public web image on the API machine without publishing port 3000."""
import re
import subprocess

from cloud import ROOT, remote

IMAGE = "ghcr.io/theryston/vozzify/web"


def published_image():
    digest = subprocess.check_output([
        "docker", "buildx", "imagetools", "inspect", IMAGE + ":latest",
        "--format", "{{.Manifest.Digest}}",
    ], text=True).strip()
    return pinned(digest)


def pinned(digest):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Use an immutable web image digest")
    return f"{IMAGE}@{digest}"


def start(ssh, image):
    if image != pinned(image.partition("@")[2]):
        raise ValueError("Unexpected web image")
    compose = (ROOT / "hosts/api.yaml").read_bytes()
    remote(ssh, f"""
        source /opt/vozzify/lib.sh
        initialize api
        test ! -e "$state/restore-review"
        test -f "$state/activated"
        check_ready
        docker pull --quiet {image}
        sed '/^WEB_IMAGE=/d' .env >.env.web
        echo WEB_IMAGE={image} >>.env.web
        cat >api.yaml.new
        env -i PATH="$PATH" HOME=/root docker compose --env-file .env.web -f api.yaml.new --profile '*' config --quiet
        mv .env.web .env
        mv api.yaml.new api.yaml
        compose --profile web up -d --no-deps --wait --wait-timeout 150 web
        compose exec -T web node -e '
          (async () => {{
            for (const url of ["http://api:3333/v1/health/ready","http://127.0.0.1:3000/pt-BR"]) {{
              const res = await fetch(url, {{ signal: AbortSignal.timeout(20000) }});
              if (!res.ok || !(await res.text()).length) process.exit(1);
              console.log(url, res.status);
            }}
          }})()'
        check_ready
    """, input=compose)


def proxy(ssh):
    caddy = (ROOT / "hosts/Caddyfile").read_text()
    # Update the contents of the file that is bind-mounted by running Caddy.
    # Reload in place so a site release does not interrupt the existing API.
    remote(ssh, """
        source /opt/vozzify/lib.sh
        initialize api
        test ! -e "$state/restore-review"
        check_ready
        cat >Caddyfile.new
        if test -n "$(compose --profile public ps -q caddy)"; then
          compose exec -T caddy caddy validate --config - --adapter caddyfile <Caddyfile.new
          compose exec -T caddy caddy reload --config - --adapter caddyfile <Caddyfile.new
        fi
        cat Caddyfile.new >Caddyfile
        unlink Caddyfile.new
    """, input=(caddy + (ROOT / "hosts/web.caddy").read_text()).encode())
