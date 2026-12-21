"""Exercise restore-only orchestration without touching AWS or host services."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import bootstrap

CONFIG = {"mode": "restore"}
IMAGE = bootstrap.release.IMAGE + "@sha256:" + "1" * 64


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch.object(bootstrap, "_run"))
        self.stage = self.enterContext(patch.object(bootstrap.release, "stage"))
        self.firewall = self.enterContext(patch.object(bootstrap.verify, "firewall"))
        self.ssh = self.enterContext(patch.object(bootstrap, "connection"))
        self.ssh.return_value.__enter__.return_value = ["ssh"]
        self.aws = self.enterContext(patch.object(bootstrap, "aws"))
        self.aws.return_value = {"state": {"name": "running"}}
        self.remote = self.enterContext(patch.object(bootstrap, "remote"))
        self.sleep = self.enterContext(patch.object(bootstrap.time, "sleep"))

    def test_fresh_hosts_are_installed_then_verified_without_activation(self):
        new = Mock(stdout="install\n")
        installed = Mock(stdout="ready\n")
        self.remote.side_effect = [new, new, installed, installed]
        bootstrap.prepare(CONFIG, IMAGE)
        self.assertEqual(self.firewall.call_args_list, [call("api", CONFIG), call("data", CONFIG)])
        self.assertEqual(self.run.call_args_list, [
            call("provision", "all"), call("peer"), call("tailnet", "api"),
            call("tailnet", "data"), call("verify", "--enable-backups"),
        ])
        self.stage.assert_called_once_with(["ssh"], IMAGE)
        subprocess.run(["bash", "-n"], input=self.remote.call_args.args[1], text=True, check=True)

    def test_prepared_or_activated_hosts_are_left_intact(self):
        for marker in ("staged", "protected"):
            with self.subTest(marker=marker):
                self.run.reset_mock()
                self.remote.side_effect = [
                    Mock(stdout=f"ready\n{marker}\nenrolled\n"),
                    Mock(stdout="ready\nprotected\nscheduled\nenrolled\n"),
                ]
                bootstrap.prepare(CONFIG, IMAGE)
                self.assertEqual(self.run.call_args_list, [call("peer"), call("verify")])
                self.stage.assert_not_called()

    def test_resumes_partial_installation_and_enrolls_only_missing_node(self):
        self.remote.side_effect = [
            Mock(stdout="ready\nstaged\nenrolled\n"),
            Mock(stdout="install\n"),
            Mock(stdout="ready\n"),
        ]
        bootstrap.prepare(CONFIG, IMAGE)
        self.assertEqual(self.run.call_args_list, [
            call("provision", "data"), call("peer"), call("tailnet", "data"),
            call("verify", "--enable-backups"),
        ])
        self.stage.assert_not_called()

    def test_no_bootstrap_for_live_mode_wrong_image_or_unsafe_firewall(self):
        with self.assertRaises(SystemExit):
            bootstrap.prepare({"mode": "public"}, IMAGE)
        with self.assertRaises(SystemExit):
            bootstrap.prepare(CONFIG, "unknown@" + IMAGE.split("@")[1])
        with self.assertRaises(ValueError):
            bootstrap.prepare(CONFIG, IMAGE + "; echo unsafe")
        self.firewall.side_effect = SystemExit("Wrong source")
        with self.assertRaisesRegex(SystemExit, "Wrong source"):
            bootstrap.prepare(CONFIG, IMAGE)
        self.ssh.assert_not_called()
        self.run.assert_not_called()
        self.stage.assert_not_called()

    def test_retries_only_initial_transport_failures(self):
        self.aws.side_effect = [{"state": {"name": name}} for name in ("pending", "running", "running")]
        self.remote.side_effect = [subprocess.CalledProcessError(255, ["ssh"]), Mock(stdout="install\n")]
        self.assertEqual(bootstrap._inspect("api", IMAGE), {"install"})
        self.assertEqual(self.sleep.call_count, 2)
        self.ssh.assert_called_with("api", bootstrap=True)

    def test_host_errors_and_damaged_protected_hosts_abort_before_writes(self):
        for result, exception in (
            (subprocess.CalledProcessError(1, ["ssh"]), subprocess.CalledProcessError),
            (Mock(stdout="protected\ninstall\n"), SystemExit),
            (Mock(stdout=""), SystemExit),
        ):
            with self.subTest(result=result), self.assertRaises(exception):
                self.remote.side_effect = [result]
                bootstrap.prepare(CONFIG, IMAGE)
        self.sleep.assert_not_called()
        self.run.assert_not_called()
        self.stage.assert_not_called()

    def test_boot_timeout_is_bounded(self):
        self.aws.return_value = {"state": {"name": "pending"}}
        with patch.object(bootstrap.time, "monotonic", side_effect=[0, 1, 301]), \
                self.assertRaisesRegex(SystemExit, "Timed out"):
            bootstrap.prepare(CONFIG, IMAGE)
        self.ssh.assert_not_called()
        self.run.assert_not_called()

    def test_remote_probe_recognizes_real_marker_and_service_combinations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            probe = bootstrap.PROBE.replace("/etc/vozzify", directory).replace(
                "/opt/vozzify", directory).replace("/etc/systemd/system", directory)
            (root / "lib.sh").write_text("""
initialize() { role=$1; }
compose() { if [[ $* == "ps -aq web-redis" ]]; then echo cache; fi; }
setting() { echo "$image"; }
""")
            services = """
docker() { return 0; }
tailscale() { echo '{"BackendState":"Running"}'; }
systemctl() { return 0; }
"""

            def inspect(role):
                script = f"expected={role}\nimage={IMAGE}\n" + services + probe
                result = subprocess.run(["bash", "-euo", "pipefail", "-c", script],
                                        capture_output=True, text=True, check=True)
                return set(result.stdout.splitlines())

            self.assertEqual(inspect("api"), {"install"})
            for name in (".env", "role", "vozzify-backup.timer"):
                (root / name).touch()
            self.assertEqual(inspect("api"), {"ready", "staged", "enrolled"})
            (root / "restored").touch()
            self.assertEqual(inspect("data"), {"ready", "protected", "scheduled", "enrolled"})


if __name__ == "__main__":
    unittest.main()
