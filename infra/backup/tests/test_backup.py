import fcntl
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backup
import drill


class BackupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.partial = self.state / "postgres.partial"
        self.env = {
            "AWS_DEFAULT_REGION": "sa-east-1",
            "AWS_ACCESS_KEY_ID": "test-id",
            "AWS_SECRET_ACCESS_KEY": "test-secret",
            "BACKUP_BUCKET": "test-bucket",
        }
        self.start(patch.dict(os.environ, self.env, clear=True))
        self.aws_calls = []
        self.command = self.start(patch.object(backup, "command", side_effect=self.fake))
        self.now = self.start(patch.object(backup, "datetime")).now
        self.now.return_value = datetime(2026, 12, 21, 0, 1, 2, tzinfo=timezone.utc)

    def start(self, context):
        self.addCleanup(context.stop)
        return context.start()

    def fake(self, args, **kwargs):
        if args[0] == "aws":
            self.aws_calls.append(args)
            return b"ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0=\n"
        if "pg_restore" in args:
            self.assertEqual(kwargs["stdin"].read(), b"abc")
        else:
            kwargs["stdout"].write(b"abc")
            kwargs["stdout"].flush()

    def test_midnight_publishes_verified_daily_before_hourly(self):
        self.partial.write_bytes(b"interrupted archive")
        backup.publish(self.state)
        self.now.assert_called_once_with(timezone.utc)
        self.assertFalse(self.partial.exists())
        self.assertEqual(
            [args[args.index("--key") + 1] for args in self.aws_calls],
            ["daily/2026-12-21.dump", "hourly/2026-12-21T00-01-02Z.dump"],
        )
        for args in self.aws_calls:
            self.assertEqual(args[0:3], ["aws", "s3api", "put-object"])
            self.assertEqual(args[args.index("--bucket") + 1], "test-bucket")
            self.assertEqual(args[args.index("--storage-class") + 1], "STANDARD")
            self.assertEqual(args[args.index("--server-side-encryption") + 1], "AES256")
            self.assertEqual(args[args.index("--checksum-algorithm") + 1], "SHA256")
            self.assertEqual(
                args[args.index("--checksum-sha256") + 1],
                "ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0=",
            )
            self.assertNotIn("test-secret", args)

    def test_regular_hour(self):
        self.now.return_value = self.now.return_value.replace(hour=23)
        backup.publish(self.state)
        self.assertEqual(len(self.aws_calls), 1)
        self.assertIn("hourly/2026-12-21T23-01-02Z.dump", self.aws_calls[0])

    def test_uses_data_project_and_container_role(self):
        backup.snapshot(self.partial)
        dump, validate = self.command.call_args_list
        for call in (dump, validate):
            self.assertEqual(call.args[0][:9], [
                "docker", "compose", "--env-file", "/opt/vozzify/.env",
                "-f", "/opt/vozzify/data.yaml", "exec", "-T", "postgres",
            ])
        self.assertIn("POSTGRES_USER", dump.args[0][-1])
        self.assertIn("POSTGRES_DB", dump.args[0][-1])

    def test_rejects_empty_dump_before_validation_and_upload(self):
        self.command.side_effect = None
        with self.assertRaisesRegex(RuntimeError, "empty file"):
            backup.publish(self.state)
        self.command.assert_called_once()
        self.assertFalse(self.partial.exists())

    def test_existing_snapshot_is_never_overwritten(self):
        self.partial.write_bytes(b"preserve me")
        with self.assertRaises(FileExistsError):
            backup.snapshot(self.partial)
        self.assertEqual(self.partial.read_bytes(), b"preserve me")

    def test_no_upload_after_failed_validation(self):
        def fail(args, **kwargs):
            if "pg_restore" in args:
                raise RuntimeError("corrupt")
            return self.fake(args, **kwargs)

        self.command.side_effect = fail
        with self.assertRaisesRegex(RuntimeError, "corrupt"):
            backup.publish(self.state)
        self.assertEqual(self.aws_calls, [])
        self.assertFalse(self.partial.exists())

    def test_failed_daily_checksum_stops_hourly_signal(self):
        def fail(args, **kwargs):
            if args[0] == "aws":
                self.aws_calls.append(args)
                return b"bad checksum"
            return self.fake(args, **kwargs)

        self.command.side_effect = fail
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            backup.publish(self.state)
        self.assertEqual(len(self.aws_calls), 1)
        self.assertIn("daily/2026-12-21.dump", self.aws_calls[0])
        self.assertFalse(self.partial.exists())

    def test_size_and_lock_checks(self):
        with patch.object(backup, "MAX_BYTES", 2):
            with self.assertRaisesRegex(RuntimeError, "safety limit"):
                backup.publish(self.state)
        self.assertFalse(self.partial.exists())
        with (self.state / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.partial.write_bytes(b"busy")
            with self.assertRaises(BlockingIOError):
                backup.publish(self.state)
        self.assertEqual(self.partial.read_bytes(), b"busy")
        self.assertEqual(self.aws_calls, [])

    def test_failed_command_does_not_print_secrets(self):
        self.command.side_effect = None
        with patch.object(subprocess, "run", side_effect=OSError("test-secret")) as run:
            with self.assertRaisesRegex(RuntimeError, "^pg_dump failed$"):
                drill.command(["docker"], phase="pg_dump")
            kwargs = run.call_args.kwargs
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", kwargs["env"])

    def test_drill_rejects_bad_download_before_restoring(self):
        self.partial.write_bytes(b"wrong data")
        with patch.object(drill, "command", return_value=b"bad") as command:
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                drill.download("bucket", "key", self.partial)
            self.assertIn("--checksum-mode", command.call_args.args[0])
            self.assertNotIn("--no-cli-pager", command.call_args.args[0])
