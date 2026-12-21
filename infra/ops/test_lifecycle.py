"""Exercise the CLI boundaries, including interrupted removals, without cloud access."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import call, patch

import control
import lifecycle
import shutdown


ACCOUNT = "123456789012"
HOSTS = {host: f"arn:{host}" for host in shutdown.HOSTS.values()}
CONFIG = dict(account=ACCOUNT, mode="restore")
BUCKET = "vozzify-pg-fixture"
STACK = dict(bucket=BUCKET, apiIp="172.26.0.12", dataIp="172.26.0.13")
RECEIPT = dict(bucket=BUCKET, postgres="retained/day/postgres.dump", redis="retained/day/queue.rdb")
DIGEST = "sha256:" + "a" * 64
IMAGE = lifecycle.release.pinned(DIGEST)


class LocalOperator(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.local = self.root / ".local"
        self.local.mkdir()
        self.pending = self.local / "shutdown.json"
        self.settings = self.local / "settings.json"
        self.settings.write_text(json.dumps(CONFIG))
        self.enterContext(patch.object(control, "LOCAL", self.local))
        self.enterContext(patch.object(control, "PENDING", self.pending))
        self.enterContext(patch.object(lifecycle, "ROOT", self.root))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def mock(self, module, name, **kwargs):
        return self.enterContext(patch.object(module, name, **kwargs))


class Commands(LocalOperator):
    def test_dry_runs_need_no_credentials_or_local_state(self):
        self.settings.unlink()
        settings = self.mock(lifecycle, "settings")
        run = self.mock(subprocess, "run")
        for verb in ("up", "deploy", "down"):
            with patch.object(sys, "argv", ["lifecycle.py", verb, "--dry-run"]):
                lifecycle.main()
        settings.assert_not_called()
        run.assert_not_called()

    def test_concurrent_or_interrupted_shutdown_blocks_restore_and_releases(self):
        with control.exclusive("down"):
            with self.assertRaisesRegex(SystemExit, "Another AWS operation"):
                with control.exclusive("restore"):
                    self.fail("Concurrent operation")
        self.pending.touch()
        for command in ("restore", "up", "deploy"):
            with self.assertRaisesRegex(SystemExit, "Shutdown incomplete"):
                with control.exclusive(command):
                    self.fail("Unfinished removal ignored")

    def test_default_deploy_drops_ambient_shutdown_flag(self):
        run = self.mock(subprocess, "run")
        with patch.dict("os.environ", VOZZIFY_SST_ACTION="offline"):
            control.sst("deploy")
            self.assertNotIn("VOZZIFY_SST_ACTION", run.call_args.kwargs["env"])
            control.sst("deploy", "retire")
            self.assertEqual(run.call_args.kwargs["env"]["VOZZIFY_SST_ACTION"], "retire")

    def test_confirmation_must_be_interactive_and_exact(self):
        with patch.object(sys, "stdin", io.StringIO("DELETE\n")), self.assertRaises(SystemExit):
            control.confirm("test", "DELETE")
        with patch.object(sys.stdin, "isatty", return_value=True), patch("builtins.input", return_value="yes"):
            with self.assertRaises(SystemExit):
                control.confirm("test", "DELETE")

    def test_up_remembers_resolved_digest_and_never_bootstraps_live_apps(self):
        run = self.mock(lifecycle, "run")
        sst = self.mock(control, "sst")
        prepare = self.mock(lifecycle.bootstrap, "prepare")
        inspect = self.mock(subprocess, "check_output", return_value=DIGEST + "\n")
        lifecycle.up(CONFIG)
        self.assertEqual(json.loads(self.settings.read_text())["image"], IMAGE)
        sst.assert_called_once_with("deploy")
        prepare.assert_called_once_with(CONFIG, IMAGE)
        inspect.assert_called_once()
        lifecycle.up(CONFIG | {"mode": "public"})
        self.assertEqual(prepare.call_count, 1)
        run.assert_called_once_with("verify")

    def deploy(self, mode, state):
        (self.root / ".sst").mkdir(exist_ok=True)
        (self.root / ".sst/outputs.json").touch()
        self.mock(lifecycle, "outputs", return_value=STACK)
        self.mock(lifecycle, "connection")
        self.mock(lifecycle, "remote").return_value.stdout = state
        with patch.object(sys, "argv", ["lifecycle.py", "deploy", "--digest", DIGEST]):
            lifecycle.deploy(CONFIG | {"mode": mode}, lifecycle.arguments())

    def test_restore_stages_only_and_checks_web_without_applying_it(self):
        run = self.mock(lifecycle, "run")
        sst = self.mock(control, "sst")
        self.deploy("restore", "staged")
        run.assert_called_once_with("release", "stage", "--digest", DIGEST)
        sst.assert_called_once_with("diff", "web-plan")
        with self.assertRaises(SystemExit):
            self.deploy("restore", "active")

    def test_activation_requires_confirmation_and_subsequent_release_reuses_it(self):
        confirm = self.mock(control, "confirm")
        run = self.mock(lifecycle, "run")
        sst = self.mock(control, "sst")
        self.deploy("preview", "staged")
        confirm.assert_called_once()
        self.assertIn(call("release", "activate", "--old-writers-stopped"), run.call_args_list)
        self.assertNotIn(call("release", "public"), run.call_args_list)
        self.assertEqual(sst.call_args_list, [call("diff"), call("deploy")])
        run.reset_mock()
        self.deploy("public", "active")
        confirm.assert_called_once()
        self.assertEqual(run.call_args_list, [call("release", "stage", "--digest", DIGEST),
                          call("release", "release"), call("release", "public"), call("verify")])

    def test_no_activation_if_web_preflight_fails(self):
        run = self.mock(lifecycle, "run")
        self.mock(control, "sst", side_effect=SystemExit("build failed"))
        with self.assertRaises(SystemExit):
            self.deploy("public", "active")
        run.assert_not_called()


class Shutdown(LocalOperator):
    def setUp(self):
        super().setUp()
        self.instances = self.mock(shutdown, "inventory", side_effect=[HOSTS, HOSTS, {}])
        self.confirm = self.mock(control, "confirm")
        self.outputs = self.mock(shutdown, "outputs", side_effect=[STACK, STACK, STACK, {"bucket": BUCKET}])
        self.mock(shutdown, "aws")
        self.prepare = self.mock(shutdown.archive, "prepare", return_value=RECEIPT)
        self.verify = self.mock(shutdown.archive, "verify")
        self.mock(shutdown, "connection")
        self.logout = self.mock(shutdown, "remote")
        self.sst = self.mock(control, "sst")
        self.pin = self.local / "vozzify-data.known_hosts"
        self.pin.touch()

    def test_confirm_then_verify_before_each_phase_and_forget_only_retired_hosts(self):
        def deploy(command, phase):
            self.assertEqual(json.loads(self.pending.read_text())["phase"], phase)
            self.assertEqual(self.verify.call_count, 1 if phase == "retire" else 2)
            self.assertTrue(self.pin.exists())
        self.sst.side_effect = deploy
        shutdown.down(CONFIG | {"mode": "public"})
        self.confirm.assert_called_once()
        self.prepare.assert_called_once_with(STACK)
        self.assertEqual(self.sst.call_args_list, [call("deploy", "retire"), call("deploy", "offline")])
        self.assertEqual(json.loads(self.settings.read_text())["mode"], "restore")
        self.assertFalse(self.pending.exists())
        self.assertFalse(self.pin.exists())
        self.assertTrue((self.local / "last-shutdown.json").exists())

    def test_cancellation_does_not_touch_services(self):
        self.confirm.side_effect = SystemExit("cancel")
        with self.assertRaises(SystemExit):
            shutdown.down(CONFIG)
        self.prepare.assert_not_called()
        self.sst.assert_not_called()
        self.logout.assert_not_called()

    def test_bad_backup_aborts_before_disarming_or_logging_out(self):
        self.verify.side_effect = SystemExit("checksum")
        with self.assertRaisesRegex(SystemExit, "checksum"):
            shutdown.down(CONFIG)
        self.sst.assert_not_called()
        self.logout.assert_not_called()
        self.assertTrue(self.pin.exists())

    def test_interrupted_second_phase_never_recreates_a_missing_host(self):
        self.sst.side_effect = [None, SystemExit("partial"), None]
        with self.assertRaisesRegex(SystemExit, "partial"):
            shutdown.down(CONFIG)
        self.assertTrue(self.pin.exists())
        remaining = {"vozzify-data": HOSTS["vozzify-data"]}
        self.instances.side_effect = [remaining, {}]
        self.outputs.side_effect = [STACK, {"bucket": BUCKET}]
        shutdown.down(CONFIG)
        self.assertEqual(self.sst.call_args_list, [call("deploy", "retire"),
                         call("deploy", "offline"), call("deploy", "offline")])
        self.assertEqual(self.prepare.call_count, 1)

    def test_never_resume_deletion_on_new_instance_or_wrong_account(self):
        record = dict(phase="offline", account=ACCOUNT, instances=HOSTS, archive=RECEIPT)
        for hosts, account in (({"vozzify-data": "new-arn"}, ACCOUNT), (HOSTS, "other")):
            with self.assertRaises(SystemExit):
                shutdown.validate(record, dict(account=account), hosts)
        self.verify.assert_not_called()
