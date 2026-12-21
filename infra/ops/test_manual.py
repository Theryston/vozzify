"""Offline operator workflows for PostgreSQL backup, restore and recovery."""

import base64
from contextlib import nullcontext, redirect_stdout, redirect_stderr
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import call, patch

import archive
import control
import lifecycle
import manual
import release


BUCKET = "vozzify-pg-test"
DATA = b"PGDMP-fixture"
HASH = base64.b64encode(hashlib.sha256(DATA).digest()).decode()
VERIFIED = dict(ChecksumSHA256=HASH, ServerSideEncryption="AES256", ETag="initial")
SOURCE = "hourly/2026-12-21T15-30-00Z.dump"
RECEIPT = f"Verified {SOURCE} ({len(DATA)} bytes)\n".encode()
CONF = {"account": "123456789012", "mode": "restore"}


class Manual(unittest.TestCase):
    def mock(self, module, name, **opts):
        return self.enterContext(patch.object(module, name, **opts))

    def setUp(self):
        self.log = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dump = self.root / "source.dump"
        self.dump.write_bytes(DATA)
        self.settings = self.mock(manual, "settings", return_value=CONF)
        self.mock(manual, "outputs", return_value={"bucket": BUCKET})
        self.confirm = self.mock(control, "confirm")
        self.aws = self.mock(manual, "aws", side_effect=self.storage)
        self.head = self.mock(archive, "head", return_value=VERIFIED)
        self.locks = self.mock(archive, "locked", side_effect=nullcontext)
        self.remote = self.mock(manual, "remote")
        self.remote.return_value.stdout = RECEIPT
        self.database = self.mock(manual, "database", return_value=b"3|5\nALTER DATABASE")
        self.retain = self.mock(archive, "retain", return_value={"postgres": "old.dump", "redis": "old.rdb"})
        self.compose = self.mock(archive, "api_compose", return_value=[b"web-redis"])
        self.local = self.mock(subprocess, "run")

    def storage(self, service, action, *args):
        if action == "get-object":
            Path(args[-1]).write_bytes(DATA)
            return VERIFIED
        self.assertIn(action, ("head-bucket", "copy-object"))
        return {}

    def test_manual_copy_requires_fresh_receipt_and_verified_download(self):
        target = self.root / "manual.dump"
        manual.backup(target)
        first = self.log.getvalue().splitlines()[0]
        self.assertRegex(first, rf"^s3://{BUCKET}/manual/[0-9TZ-]+[0-9a-f]{{32}}\.dump$")
        self.assertEqual(target.read_bytes(), DATA)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.head.call_args_list, [
            call(BUCKET, SOURCE, len(DATA)), call(BUCKET, first.split("/", 3)[3], len(DATA))])
        operation = self.aws.call_args_list[1].args
        self.assertEqual(operation[operation.index("--copy-source") + 1], BUCKET + "/" + SOURCE)
        self.assertEqual(operation[operation.index("--copy-source-if-match") + 1], "initial")
        self.retain.assert_not_called()
        self.compose.assert_not_called()

    def test_no_backup_overwrite_or_fallback_to_old_s3_dump(self):
        with self.assertRaises(SystemExit):
            manual.backup(self.dump)
        self.aws.assert_not_called()
        self.remote.return_value.stdout = b""
        with self.assertRaises(SystemExit):
            manual.backup(None)
        self.head.assert_not_called()

    def test_mismatch_or_timed_expiration_is_rejected(self):
        for change in ({"ChecksumSHA256": "invalid"}, {"Expiration": "tomorrow"}):
            self.head.side_effect = [VERIFIED, VERIFIED | change]
            with self.assertRaises(SystemExit):
                manual.backup(None)

    def test_failed_download_verification_never_exposes_a_partial_file(self):
        target = self.root / "new.dump"
        self.head.return_value = VERIFIED | {"ChecksumSHA256": "different"}
        with self.assertRaises(SystemExit):
            manual.backup(target)
        self.assertFalse(target.exists())

    def test_check_only_needs_no_aws_for_local_files_and_never_connects_to_hosts(self):
        manual.restore(str(self.dump), True)
        self.assertIn(str(self.dump), self.local.call_args.args[0])
        self.settings.assert_not_called()
        self.aws.assert_not_called()
        manual.restore(f"s3://{BUCKET}/{SOURCE}", True)
        self.assertFalse(Path(self.local.call_args.args[0][-1]).exists())
        self.assertEqual(self.local.call_count, 2)
        self.locks.assert_not_called()
        self.confirm.assert_not_called()

    def test_rejects_invalid_local_or_untrusted_s3_source_before_staging(self):
        self.dump.write_bytes(b"SELECT 1")
        for source in (str(self.dump), f"s3://other/{SOURCE}", f"s3://{BUCKET}/manual/../other.dump",
                       f"s3://{BUCKET}/retained/queue.rdb"):
            with self.assertRaises(SystemExit):
                manual.restore(source, False)
        self.locks.assert_not_called()
        self.confirm.assert_not_called()

    def test_confirmation_and_staging_precede_any_interruption(self):
        self.confirm.side_effect = SystemExit("cancel")
        with self.assertRaisesRegex(SystemExit, "cancel"):
            manual.restore(str(self.dump), False)
        self.locks.assert_not_called()
        self.confirm.side_effect = None
        self.database.side_effect = SystemExit("invalid archive")
        with self.assertRaisesRegex(SystemExit, "invalid archive"):
            manual.restore(str(self.dump), False)
        self.compose.assert_not_called()
        self.retain.assert_not_called()

    def test_backup_failure_restarts_only_previously_running_writers_and_discards_stage(self):
        self.compose.side_effect = [[b"api"], [], [b"web-redis"], []]
        self.retain.side_effect = SystemExit("bad backup")
        with self.assertRaisesRegex(SystemExit, "bad backup"):
            manual.restore(str(self.dump), False)
        self.assertEqual(self.compose.call_args_list[-1], call("api", "start api"))
        self.assertEqual([c.args[2] for c in self.database.call_args_list], ["stage", "discard"])

    def test_uncertain_commit_does_not_restart_writers(self):
        self.compose.side_effect = [[b"api", b"caddy"], [], [], [b"web-redis"]]
        self.database.side_effect = [b"3|5\nALTER DATABASE", SystemExit("SSH lost"), None]
        with self.assertRaisesRegex(SystemExit, "SSH lost"):
            manual.restore(str(self.dump), False)
        self.assertEqual([c.args[1] for c in self.compose.call_args_list][1:],
                         ["stop caddy", "stop api", "ps --services"])
        self.retain.assert_called_once_with(BUCKET, "data")

    def test_restore_keeps_existing_api_off_and_reads_stream_from_byte_zero(self):
        def execute(data, suffix, operation, stream=None):
            if operation == "stage":
                self.assertEqual(stream.read(), DATA)
                return b"3|5\nALTER DATABASE"
            self.assertEqual(operation, "swap")
            self.retain.assert_called_once_with(BUCKET, "data")
        self.database.side_effect = execute
        manual.restore(str(self.dump), False)
        self.assertEqual([c.args[1] for c in self.compose.call_args_list],
                         ["ps --services --status running", "ps --services"])
        self.assertIn("vozzify_previous_", self.log.getvalue())

    def test_live_replacement_is_marked_for_review_before_attempting_swap(self):
        def execute(data, suffix, operation, stream=None):
            if operation == "stage":
                return b"3|5\nALTER DATABASE"
            command = self.remote.call_args.args[1]
            self.assertIn("test -f /etc/vozzify/activated", command)
            self.assertIn(f"echo {suffix} > /etc/vozzify/restore-review", command)
        self.database.side_effect = execute
        self.compose.side_effect = [[b"api", b"caddy"], [], [], [b"web-redis"]]
        manual.restore(str(self.dump), False)


class Review(unittest.TestCase):
    marker = "review-" + "a" * 32

    def setUp(self):
        self.enterContext(patch.object(lifecycle, "connection"))
        self.remote = self.enterContext(patch.object(lifecycle, "remote"))
        self.remote.return_value.stdout = self.marker
        self.confirm = self.enterContext(patch.object(control, "confirm"))

    def test_confirmation_required_even_if_this_api_was_previously_active(self):
        with self.assertRaises(SystemExit):
            lifecycle.release_mode(CONF)
        self.confirm.assert_not_called()
        result = lifecycle.release_mode(CONF | {"mode": "public"})
        self.assertEqual(self.confirm.call_args.args[1], "RESUME vozzify/production")
        self.assertEqual(result, self.marker)
        self.confirm.side_effect = SystemExit("cancel")
        with self.assertRaisesRegex(SystemExit, "cancel"):
            lifecycle.release_mode(CONF | {"mode": "preview"})

    def test_resume_checks_marker_rebuilds_index_and_only_resets_web_cache(self):
        lifecycle.resume(self.marker)
        command = self.remote.call_args.args[1]
        subprocess.run(["bash", "-n", "-c", command], check=True)
        self.assertIn("expected=" + "a" * 32, command)
        self.assertIn('test "$(cat "$state/restore-review")" = "$expected"', command)
        self.assertLess(command.index("migrate.js"), command.index("--sync-sonic-index"))
        self.assertLess(command.index("--sync-sonic-index"), command.index("compose up"))
        self.assertIn("exec -T web-redis", command)
        self.assertNotIn("exec -T redis ", command)
        self.assertLess(command.index("check_ready"), command.index("restore-reviewed"))
        with self.assertRaises(SystemExit):
            lifecycle.resume("review-unsafe")

    def test_lower_level_commands_cannot_skip_restore_review(self):
        self.enterContext(patch.object(release, "settings", return_value={"mode": "public"}))
        self.enterContext(patch.object(release, "connection", side_effect=nullcontext))
        self.enterContext(patch.object(release.os, "umask"))
        remote = self.enterContext(patch.object(release, "remote"))
        for action in ("activate", "release", "public"):
            with self.subTest(action=action), patch.object(
                sys, "argv", ["release.py", action, "--old-writers-stopped"]
            ):
                release.main()
                role, command = remote.call_args.args
                self.assertEqual(role, "api")
                self.assertLess(command.index("test -e /etc/vozzify/restore-review"),
                                command.index("exit 1"))
                self.assertLess(command.index("exit 1"), command.index("bash "))
                subprocess.run(["bash", "-n", "-c", command], check=True)


if __name__ == "__main__":
    unittest.main()
