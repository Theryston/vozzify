"""Select the images that changed since the last successful Lightsail release."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def deployed_sha(bucket):
    if not re.fullmatch(r"vozzify-delivery-[0-9]{12}", bucket):
        raise ValueError("Unexpected deployment bucket")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory, "current.json")
        result = subprocess.run(
            ["aws", "s3api", "get-object", "--bucket", bucket, "--key",
             "production/current.json", "--region", "sa-east-1", str(path)],
            capture_output=True,
        )
        if result.returncode and b"(NoSuchKey)" in result.stderr:
            return None
        result.check_returncode()
        state = json.loads(path.read_bytes())
        if state == {"sha": None}:
            return None
        sha = state["sha"]
        if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
            raise ValueError("Invalid production revision")
        return sha


def changed(base, head):
    if not base or base == "0" * 40:
        return None
    if not re.fullmatch("[0-9a-f]{40}", base) or not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError("Invalid comparison revision")
    if subprocess.run(["git", "cat-file", "-e", base + "^{commit}"], stderr=subprocess.DEVNULL).returncode:
        # A deleted history can no longer be compared to the deployed commit.
        return None
    paths = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, head, "--"]
    )
    return {os.fsdecode(path) for path in paths.split(b"\0") if path}


def affects_image(path, app):
    if path in ("package.json", "nub.lock", ".node-version", "tsconfig.base.json", ".dockerignore"):
        return True
    if path == f".github/workflows/{app}-image.yml":
        return True
    if path.endswith((".md", ".spec.ts", ".test.ts")):
        return False
    if path.startswith(("apps/api/test/", "apps/api/sonic/", "apps/web/e2e/")):
        return False
    if path.startswith("packages/design-tokens/"):
        return app == "web"
    if path.startswith(("apps/api/", "apps/web/")):
        return path.startswith(f"apps/{app}/")
    # Both Dockerfiles collect manifests from all the other workspaces.
    return path.startswith("packages/contracts/") or bool(
        re.fullmatch(r"(apps|packages)/[^/]+/package\.json", path)
    )


def needs_infra(paths):
    return paths is None or any(
        path.startswith("infra/") or path in ("package.json", ".github/workflows/aws-infrastructure.yml")
        for path in paths
    )


def plan(bucket, head, before):
    # Comparing just the latest push can omit an app after a failed or superseded run.
    base = deployed_sha(bucket)
    paths = changed(base, head)
    results = {
        app: paths is None or any(affects_image(path, app) for path in paths)
        for app in ("api", "web")
    }
    # Validate infra-only pushes even when they revert to the deployed revision.
    results["infra"] = needs_infra(paths) or (before != base and needs_infra(changed(before, head)))
    return results


if __name__ == "__main__":
    selection = plan(os.environ["DELIVERY_BUCKET"], os.environ["GITHUB_SHA"], os.environ["BEFORE_SHA"])
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for name, needed in selection.items():
            print(f"{name}={str(needed).lower()}", file=output)
    print("Selected:", ", ".join(name for name, needed in selection.items() if needed) or "none")
