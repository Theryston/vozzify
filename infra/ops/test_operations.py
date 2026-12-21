"""Offline provisioning and restore tests with a throwaway filesystem."""
import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cloud
import provision

STACK = dict(apiIp="172.26.1.20", dataIp="172.26.1.21", bucket="fixture")
CONFIG = dict(vpcCidr="172.31.0.0/16", restoreClientIp="100.66.1.12")
ROLE = "data"
NAME = cloud.HOSTS[ROLE]


class Operations(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name in (".local", ".sst", "hosts", "backup", "ops"):
            (self.root / name).mkdir()
        for module in (cloud, provision):
            self.enterContext(patch.object(module, "ROOT", self.root))
        (self.root / ".sst/outputs.json").write_text(json.dumps(STACK))
        self.host = dict(name=NAME, state={"name": "running"}, privateIpAddress=STACK["dataIp"],
                         publicIpAddress="192.0.2.1", tags=[dict(key="Project", value="vozzify")])
        self.access = dict(username="ubuntu", ipAddress=self.host["publicIpAddress"], privateKey="fixture",
                           certKey="cert", hostKeys=[dict(algorithm="ssh-ed25519", publicKey="pin")])

    def test_account_and_instance_must_match(self):
        (self.root / ".local/settings.json").write_text('{"account":"100"}')
        with patch.object(cloud, "aws", return_value={"Account": "200"}), self.assertRaises(SystemExit):
            cloud.settings()
        for change in ({"state": {"name": "stopped"}}, {"tags": []}, {"privateIpAddress": STACK["apiIp"]}):
            with patch.object(cloud, "aws", return_value={"instance": self.host | change}):
                with self.assertRaises(SystemExit):
                    cloud.describe(ROLE)

    def test_verified_host_pin_is_reused_and_ephemeral_key_removed(self):
        pin = self.root / ".local" / (NAME + ".known_hosts")
        with patch.object(cloud, "aws", return_value={"instance": self.host, "accessDetails": self.access}), \
                patch.object(subprocess, "run") as run:
            for offered in ("pin", "changed"):
                self.access["hostKeys"][0]["publicKey"] = offered
                with cloud.connection(ROLE, bootstrap=True) as ssh:
                    self.assertEqual(pin.read_text(), f"{NAME} ssh-ed25519 pin\n")
                    self.assertIn(f"HostKeyAlias={NAME}", ssh)
                    self.assertIn(f"UserKnownHostsFile={pin}", ssh)
                    self.assertIn("StrictHostKeyChecking=yes", ssh)
                    key = Path(ssh[ssh.index("-i") + 1])
                    self.assertEqual(key.stat().st_mode & 0o777, 0o600)
                self.assertFalse(key.exists())
            run.assert_not_called()

    def test_ssh_destination_mismatch_aborts_before_bootstrap(self):
        self.access.update(ipAddress="192.0.2.2", hostKeys=[])
        with patch.object(cloud, "aws", return_value={"instance": self.host, "accessDetails": self.access}), \
                patch.object(subprocess, "run") as run, self.assertRaises(SystemExit):
            with cloud.connection(ROLE, bootstrap=True):
                self.fail("Unexpected SSH destination accepted")
        run.assert_not_called()

    def test_role_specific_secrets_and_bundle_permissions(self):
        for path in ("hosts/api.yaml", "hosts/data.yaml", "hosts/integrations.env", "ops/restore.sh"):
            (self.root / path).touch()
        for role in ("api", "data"):
            def fake_ssm(*args):
                return {"Parameters": [{"Name": name, "Value": name.split("/")[-1]}
                                       for name in args[args.index("--names") + 1:]]}

            with patch.object(provision, "aws", side_effect=fake_ssm):
                secrets = provision.parameters(role)
            env, backup = provision.environments(role, CONFIG, STACK, secrets)
            self.assertEqual(env["PRIVATE_IP"], STACK[role + "Ip"])
            self.assertFalse(any(key.startswith("AWS_") for key in env))
            self.assertEqual("RESTORE_CLIENT_IP" in env, role == "data")
            self.assertEqual("VPC_CIDR" in env, role == "api")
            self.assertEqual("WEB_REDIS_PASSWORD" in secrets, role == "api")
            self.assertEqual("AWS_SECRET_ACCESS_KEY" in secrets, role == "data")
            with tarfile.open(fileobj=io.BytesIO(provision.bundle(role, env, backup))) as tar:
                self.assertEqual(tar.getmember("opt/vozzify/.env").mode, 0o600)
                self.assertNotIn("opt/vozzify/integrations.env", tar.getnames())
                self.assertIn(f"opt/vozzify/{role}.yaml", tar.getnames())
                self.assertEqual("etc/vozzify/backup.env" in tar.getnames(), role == "data")
                if role == "data":
                    self.assertEqual(tar.getmember("etc/vozzify/backup.env").mode, 0o600)
                    self.assertEqual(backup["AWS_SECRET_ACCESS_KEY"], "BackupSecret")
                else:
                    self.assertFalse(backup)

    def test_refuses_unpinned_image_and_multiline_values(self):
        with self.assertRaises(SystemExit):
            provision.environments("api", CONFIG | {"image": "ghcr.io/theryston/vozzify/api:latest"}, STACK, {})
        with self.assertRaises(ValueError):
            provision.bundle("api", {"KEY": "value\nSECOND=value"}, {})

    def restore(self, case):
        source = Path(__file__).with_name("restore.sh").read_text()
        self.assertIn("source /opt/vozzify/lib.sh", source)
        script = source.replace("source /opt/vozzify/lib.sh", "source ./mock.sh")
        (self.root / "backup/enable-backups.sh").write_text("touch enabled\n")
        (self.root / "mock.sh").write_text(r"""
set -euo pipefail
state=$PWD
initialize() { [[ $1 == data ]]; }
fail() { echo "$*" >&2; exit 1; }
mktemp() { command mktemp "$PWD/temporary.XXXXXXXX"; }
compose() {
  echo "$*" >> calls
  case "$*" in
    *" psql "*) if [[ $CASE == nonempty ]]; then echo 3; else echo 0; fi ;;
    *" pg_restore --file="*) [[ $CASE != malformed ]] ;;
    *" pg_restore --list"*) echo "1 TABLE public users postgres"
      if [[ $CASE != missing ]]; then echo "2 TABLE public tracks postgres"; fi ;;
    *" pg_restore --exit-on-error"*) [[ $CASE != failed ]] ;;
    *) exit 2 ;;
  esac
}
""")
        return subprocess.run(["bash", "-c", script], cwd=self.root, input="fixture", text=True,
                              capture_output=True, env={"PATH": os.environ["PATH"], "CASE": case})

    def test_refuses_nonempty_database_and_bad_archives_before_any_write(self):
        for case, message in (("nonempty", "not empty"), ("malformed", "Invalid PostgreSQL archive"),
                              ("missing", "Missing required table tracks")):
            result = self.restore(case)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertNotIn("--single-transaction", (self.root / "calls").read_text())
            self.assertFalse(list(self.root.glob("temporary.*")))
            self.assertFalse((self.root / "restored").exists())
            self.assertFalse((self.root / "enabled").exists())

    def test_only_successful_atomic_restore_marks_complete_and_enables_backups(self):
        self.assertNotEqual(self.restore("failed").returncode, 0)
        self.assertFalse((self.root / "restored").exists())
        self.assertFalse((self.root / "enabled").exists())
        self.assertEqual(self.restore("valid").returncode, 0)
        self.assertIn("--exit-on-error --single-transaction", (self.root / "calls").read_text())
        self.assertTrue((self.root / "enabled").exists())
        self.assertIn("Already restored", self.restore("valid").stderr)


if __name__ == "__main__":
    unittest.main()
