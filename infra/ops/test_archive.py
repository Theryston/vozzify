"""Exercise the teardown handoff without AWS, SSH, Docker or production data."""

import base64
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import MagicMock, patch

import archive


BUCKET = "vozzify-pg-fixture"
HOURLY = "hourly/2026-12-21T15-00-00Z.dump"
QUEUE = b"REDIS0012\x00\xff\n"
SQL = b"PGDMP-example"
SOURCE = dict(bucket=BUCKET)


class Archive(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.active = {"api", "caddy", "web-redis"}
        self.store = {HOURLY: SQL}
        self.receipt = f"Verified {HOURLY} ({len(SQL)} bytes)\n".encode()
        self.queue = QUEUE
        self.error = {}
        self.path = None
        self.enterContext(patch.object(archive, "locked", self.lock))
        self.enterContext(patch.object(archive, "remote", self.remote))
        self.enterContext(patch.object(archive, "aws", self.aws))

    @contextmanager
    def lock(self, role):
        self.events.append("lock " + role)
        try:
            yield role
        finally:
            self.events.append("release " + role)

    def remote(self, role, cmd, **opts):
        if role == "api":
            operation = cmd.split("compose --profile '*' ")[1]
            self.events.append(operation)
            verb, *names = operation.split()
            if verb == "stop":
                self.active.difference_update(names)
            elif verb == "start":
                self.active.update(names)
            return subprocess.CompletedProcess([], 0, stdout="\n".join(self.active).encode())
        if cmd.startswith("grep"):
            self.assertIn(f"BACKUP_BUCKET={BUCKET} ", cmd)
            return
        self.assertEqual(self.active, {"web-redis"})
        self.events.append("capture")
        subprocess.run(["bash", "-n", "-c", cmd], check=True)
        self.assertLess(cmd.index("systemctl stop"), cmd.index("backup.py publish"))
        self.assertLess(cmd.index("redis-cli SAVE"), cmd.index("redis-check-rdb"))
        self.assertLess(cmd.index("redis-check-rdb"), cmd.index("cat /data/dump.rdb"))
        opts["stdout"].write(self.queue)
        self.path = Path(opts["stdout"].name)
        digest = hashlib.sha256(QUEUE).hexdigest().encode()
        return subprocess.CompletedProcess([], 0, stderr=self.receipt + digest + b"  /data/dump.rdb\n")

    def aws(self, service, action, *args):
        self.assertEqual(service, "s3api")
        self.events.append(action)
        options = dict(zip(args[::2], args[1::2], strict=True))
        self.assertEqual(options["--bucket"], BUCKET)
        key = options["--key"]
        if action == "head-object":
            self.assertEqual(options["--checksum-mode"], "ENABLED")
            data = self.store[key]
            sha = base64.b64encode(hashlib.sha256(data).digest()).decode()
            attrs = dict(ContentLength=len(data), ChecksumSHA256=sha,
                         ServerSideEncryption="AES256", ETag="source-revision")
            if key.endswith("queue.rdb"):
                attrs.update(self.error)
            return attrs
        self.assertTrue(key.startswith("retained/"))
        self.assertEqual(options["--server-side-encryption"], "AES256")
        self.assertEqual(options["--checksum-algorithm"], "SHA256")
        if action == "copy-object":
            self.assertEqual(options["--copy-source"], BUCKET + "/" + HOURLY)
            self.assertEqual(options["--copy-source-if-match"], "source-revision")
            self.store[key] = self.store[HOURLY]
        else:
            self.assertEqual(action, "put-object")
            self.assertEqual(options["--if-none-match"], "*")
            self.assertEqual(Path(options["--body"]), self.path)
            self.store[key] = self.path.read_bytes()
            self.assertEqual(options["--checksum-sha256"],
                             base64.b64encode(hashlib.sha256(QUEUE).digest()).decode())

    def test_drain_capture_and_verify_both_retained_copies_before_unlock(self):
        record = archive.prepare(SOURCE)
        self.assertEqual(self.events, [
            "lock api", "lock data", "ps --services --status running", "stop caddy",
            "stop api", "ps --services", "capture", "head-object", "copy-object",
            "put-object", "head-object", "head-object", "release data", "release api",
        ])
        self.assertFalse(self.path.exists())
        self.assertEqual(self.active, {"web-redis"})
        self.assertEqual(self.store[record["postgres"]], SQL)
        self.assertEqual(self.store[record["redis"]], QUEUE)
        self.assertEqual(Path(record["postgres"]).parent, Path(record["redis"]).parent)
        archive.verify(json.loads(json.dumps(record)))
        self.store[record["postgres"]] = b"x" * len(SQL)
        with self.assertRaises(SystemExit):
            archive.verify(record)

    def test_never_activates_restore_mode_even_when_archival_fails(self):
        self.active = {"web-redis"}
        self.receipt = b""
        with self.assertRaisesRegex(SystemExit, "receipt"):
            archive.prepare(SOURCE)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.active, {"web-redis"})
        self.assertNotIn("copy-object", self.events)

    def test_rejects_inconsistent_queue_and_restarts_only_previous_runtime(self):
        self.active = {"api", "web-redis"}
        self.queue = QUEUE + b"changed"
        with self.assertRaisesRegex(SystemExit, "checksum mismatch"):
            archive.prepare(SOURCE)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.active, {"api", "web-redis"})
        self.assertIn("start api", self.events)
        self.assertNotIn("copy-object", self.events)

    def test_failed_retention_checks_restore_existing_services(self):
        for wrong in (dict(ContentLength=0), dict(ChecksumSHA256=""), dict(Expiration="tomorrow"),
                      dict(ServerSideEncryption="none")):
            self.error = wrong
            with self.subTest(wrong=wrong), self.assertRaises(SystemExit):
                archive.prepare(SOURCE)
            self.assertEqual(self.active, {"api", "web-redis", "caddy"})
            self.assertFalse(self.path.exists())

    def test_reject_unexpected_bucket_before_connecting(self):
        with self.assertRaises(SystemExit):
            archive.prepare({"bucket": "unrelated"})
        self.assertFalse(self.events)

    def test_no_retry_with_rotating_dumps_or_keys_from_another_shutdown(self):
        record = archive.prepare(SOURCE)
        other = archive.prepare(SOURCE)
        for change in ({"postgres": HOURLY}, {"redis": other["redis"]}):
            with self.assertRaisesRegex(SystemExit, "matching pair"):
                archive.verify(record | change)


class HostLock(unittest.TestCase):
    def test_guard_failure_never_grants_access(self):
        session = MagicMock()
        proc = MagicMock()
        proc.__enter__.return_value.stdout.readline.return_value = b""
        with patch.object(archive, "connection", return_value=session), \
                patch.object(subprocess, "Popen", return_value=proc), self.assertRaises(SystemExit):
            with archive.locked("data"):
                self.fail("A failed lock granted access")


if __name__ == "__main__":
    unittest.main()
