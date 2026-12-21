"""Run the production shell release against isolated Compose and Docker fixtures."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PREFIX = "ghcr.io/theryston/vozzify/"
A, B, C, D = ("sha256:" + letter * 64 for letter in "abcd")

# The real lib.sh supplies settings and shell options. The doubles record
# operations and persist the running image IDs separately from configuration.
FIXTURE = r"""
state=$PWD/state
id() { echo 0; }
ip() { echo "inet 172.26.0.2/20"; }
systemctl() { [[ $* == 'is-active --quiet vozzify-ingress.service' && $fault != ingress ]]; }
python3() { [[ $* == 'settings.py activate' && $fault != settings ]]; }
df() {
  if [[ $fault == space ]]; then echo 'dev 2 1 1'; else echo 'dev 3 1 2097152'; fi
}
check_ready() { [[ $fault != readiness || ! -e changed ]]; }
docker() {
  local ref=${!#}
  case "$1" in
    image) echo "${ref#*@}" ;;
    inspect)
      local status=healthy
      if [[ $fault == unhealthy && -f changed && $ref == api ]]; then status=unhealthy; fi
      echo "$(cat "$ref") running $status"
      ;;
    pull)
      echo "pull $ref" >> events
      [[ $fault != pull ]]
      ;;
    *) return 1 ;;
  esac
}
compose() {
  local env=.env target=${!#} phase=old
  if [[ $1 == --env-file ]]; then
    env=$2
    phase=new
    shift 2
  fi
  [[ $1 == --profile ]] || return 1
  shift 2
  case "$1" in
    ps) printf '%s' "$target" ;;
    config) [[ $fault != config ]] ;;
    run)
      echo "migrate $phase" >> events
      echo 'sensitive database error' >&2
      [[ $* == 'run --rm --no-deps -T api node dist/database/migrate.js' && $fault != migration ]]
      ;;
    up)
      [[ $* == *'--no-deps --pull never --wait '* ]] || return 1
      echo "up $phase $target" >> events
      if [[ $phase == new ]]; then touch changed; else rm -f changed; fi
      if [[ $phase == old && $fault == rollback ]]; then return 1; fi
      if [[ $phase == new && $fault == mismatch && $target == web ]]; then return 0; fi
      sed -n "s/^${target^^}_IMAGE=.*@//p" "$env" > "$target"
      [[ $phase != new || $fault != "$target" ]]
      ;;
    exec) [[ $fault != rollback && $fault != smoke || ! -f changed ]] ;;
    *) return 1 ;;
  esac
}
"""


class Apply(unittest.TestCase):
    def setUp(self):
        self.host = Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = (HERE / "apply.sh").read_text().replace("/opt/vozzify", str(self.host))
        (self.host / "apply.sh").write_text(script)
        lib = (HERE.parent / "hosts/lib.sh").read_text()
        (self.host / "lib.sh").write_text(lib + FIXTURE)
        self.state = self.host / "state"
        self.state.mkdir()
        for marker in ("activated", "public", "role"):
            (self.state / marker).write_text("api")
        self.env = self.host / ".env"
        self.old = (f"HOST_ROLE=api\nPRIVATE_IP=172.26.0.2\nAPI_IMAGE={PREFIX}api@{A}\n"
                    f"WEB_IMAGE={PREFIX}web@{B}\nOTHER=preserved\n")
        self.reset()

    def reset(self):
        self.env.write_text(self.old)
        for key, value in (("api", A), ("web", B), ("events", "")):
            (self.host / key).write_text(value)

    def apply(self, api="-", web="-", fault="", code=0):
        result = subprocess.run(["bash", "apply.sh", api, web], cwd=self.host, capture_output=True,
                                env={"PATH": os.environ["PATH"], "fault": fault})
        self.assertEqual((result.stdout, result.stderr), (b"", b""))
        self.assertEqual(result.returncode, code)
        self.assertFalse(list(self.host.glob(".env.delivery.*")))
        return (self.host / "events").read_text().splitlines()

    def assert_live(self, api=A, web=B):
        self.assertEqual((self.host / "api").read_text().strip(), api)
        self.assertEqual((self.host / "web").read_text().strip(), web)
        self.assertEqual(self.env.read_text(), self.old.replace(A, api).replace(B, web))

    def test_only_changed_service_is_replaced_and_only_api_migrates(self):
        self.assertEqual(self.apply(A, "-"), [])
        self.assertEqual(self.apply("-", D), [f"pull {PREFIX}web@{D}", "up new web"])
        self.assert_live(A, D)
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o600)
        self.reset()
        self.assertEqual(self.apply(C, B), [f"pull {PREFIX}api@{C}", "migrate new", "up new api"])
        self.assert_live(C, B)

    def test_both_images_are_staged_before_migrating(self):
        self.assertEqual(self.apply(C, D), [f"pull {PREFIX}api@{C}", f"pull {PREFIX}web@{D}",
                                          "migrate new", "up new api", "up new web"])
        self.assert_live(C, D)

    def test_compose_uses_candidate_pins_without_replacing_the_live_file(self):
        (self.host / "api.yaml").write_bytes((HERE.parent / "hosts/api.yaml").read_bytes())
        self.env.write_text(self.old + "DATA_IP=172.26.0.3\nWEB_REDIS_PASSWORD=test\nPOSTGRES_USER=test\n"
                            "POSTGRES_DB=test\nPOSTGRES_PASSWORD=test\nREDIS_PASSWORD=test\n"
                            "SONIC_PASSWORD=test\nREVALIDATE_SECRET=test\n")
        (self.host / ".candidate").write_text(self.env.read_text().replace(A, C).replace(B, D))
        # Keep Compose away from the operator's Docker configuration.
        lib = (HERE.parent / "hosts/lib.sh").read_text()
        (self.host / "lib.sh").write_text(lib.replace("HOME=/root", 'HOME="$PWD"'))
        command = "source ./lib.sh; role=api; compose --env-file .candidate --profile '*' config --images"
        images = subprocess.check_output(["bash", "-c", command], cwd=self.host, text=True,
                                         env={"PATH": os.environ["PATH"]}).splitlines()
        self.assertIn(PREFIX + "api@" + C, images)
        self.assertIn(PREFIX + "web@" + D, images)
        self.assertIn(PREFIX + "api@" + A, self.env.read_text())

    def test_refuses_nonproduction_unpinned_or_unhealthy_hosts(self):
        for marker in ("activated", "public"):
            (self.state / marker).unlink()
            self.assertEqual(self.apply(C, D, code=1), [])
            (self.state / marker).touch()
        (self.state / "restore-review").touch()
        self.assertEqual(self.apply(C, D, code=1), [])
        (self.state / "restore-review").unlink()
        for fault in ("ingress", "settings", "space"):
            self.assertEqual(self.apply(C, D, fault, code=1), [])
        for invalid in ("latest", C + ";false", "docker.io/api@" + C, C[:-1], C.upper()):
            self.assertEqual(self.apply(invalid, D, code=1), [])
            self.assertEqual(self.apply(C, invalid, code=1), [])
        self.env.write_text(self.old.replace(PREFIX, "docker.io/"))
        self.assertEqual(self.apply(C, D, code=1), [])
        self.reset()
        (self.host / "api").write_text(C)
        self.assertEqual(self.apply(C, D, code=1), [])

    def test_preparation_failure_leaves_runtime_intact(self):
        for fault in ("pull", "config", "migration"):
            with self.subTest(fault=fault):
                self.reset()
                events = self.apply(C, D, fault, code=1)
                self.assertFalse(any(e.startswith("up ") for e in events))
                self.assert_live()

    def test_rollback_after_partial_activation_or_unverified_digest(self):
        for fault in ("api", "web", "smoke", "mismatch", "unhealthy", "readiness"):
            with self.subTest(fault=fault):
                self.reset()
                events = self.apply(C, D, fault, code=1)
                self.assertEqual(events.count("migrate new"), 1)
                self.assertIn("up old api", events)
                self.assertEqual("up old web" in events, "up new web" in events)
                self.assert_live()

    def test_only_web_rolls_back_and_rollback_failure_is_distinct(self):
        events = self.apply("-", D, "web", code=1)
        self.assertEqual(events[-2:], ["up new web", "up old web"])
        self.assert_live()
        self.reset()
        events = self.apply(C, D, "rollback", code=2)
        self.assertEqual(events[-2:], ["up old api", "up old web"])
        self.assertEqual(self.env.read_text(), self.old)
