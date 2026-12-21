"""Synthetic Docker/journal streams and persistent forwarding limits."""

import contextlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import collect
import sources


class SourceTests(unittest.TestCase):
    def test_local_driver_frames_keep_time_and_bound_message_size(self):
        def frame(channel, message):
            data = b"2026-01-01T00:00:00.123456789Z " + message
            return struct.pack(">BxxxI", channel, len(data)) + data
        raw = frame(1, b"ready") + frame(2, b"a" * 9000)
        self.assertEqual(list(sources.frames(io.BytesIO(raw))),
                         [(1767225600, "ready"), (1767225600, "a" * 8192)])
        with self.assertRaises(OSError):
            list(sources.frames(io.BytesIO(raw[:-1])))

    def test_container_and_unit_routes_are_explicit_and_host_specific(self):
        with patch("sources.container_logs") as docker, patch("sources.journal") as journal:
            api = dict(sources.sources("api", 1, 2))
            self.assertEqual(set(api), {"api", "web", "caddy", "redis-web", "system-api"})
            docker.assert_any_call("vozzify-api-web-redis-1", 1, 2)
            data = dict(sources.sources("data", 2, 3))
            self.assertEqual(set(data), {"postgres", "redis-api", "sonic", "backup", "system-data"})
            docker.assert_any_call("vozzify-data-redis-1", 2, 3)
            journal.assert_any_call(["vozzify-backup.service"], 2, 3)

    def test_journal_selects_text_messages_only(self):
        records = b'{"__REALTIME_TIMESTAMP":"4100000","MESSAGE":"done"}\n{"MESSAGE":[12]}'
        with patch("subprocess.check_output", return_value=records) as read:
            self.assertEqual(list(sources.journal(["docker.service"], 3, 5)), [(4, "done")])
            self.assertIn("--unit=docker.service", read.call_args.args[0])


class CollectorTests(unittest.TestCase):
    def setUp(self):
        path = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(contextlib.chdir(path))
        Path("feed").mkdir()
        self.sources = self.enterContext(patch("collect.sources"))

    def events(self):
        return [json.loads(line) for line in collect.OUTPUT.read_text().splitlines()]

    def test_restart_retains_cursor_and_rejects_untrusted_event_data(self):
        raw = '{"message":"connection refused token=private","service":"spoof","level":"error"}'
        self.sources.return_value = [("api", [(998, raw), (1000, raw)])]
        collect.collect("api", 1000)
        self.sources.assert_called_with("api", 940, 1000)
        collect.collect("api", 1001)
        self.sources.assert_called_with("api", 1000, 1001)
        self.assertNotIn("private", collect.OUTPUT.read_text())
        self.assertNotIn("spoof", collect.OUTPUT.read_text())
        self.assertEqual([e["service"] for e in self.events() if e["level"] == "error"], ["api", "api"])
        self.assertEqual(sum(e.get("event") == "heartbeat" for e in self.events()), 1)

    def test_cap_survives_restarts_and_reserves_room_for_one_warning(self):
        self.sources.return_value = [("web", [(990, "fetch failed")] * 10000)]
        collect.collect("api", 1000)
        size = collect.OUTPUT.stat().st_size
        self.assertLess(size + 26 * len(self.events()), collect.HOURLY)
        self.assertLessEqual(collect.HOURLY * 2 * 31 * 24, 1_860_000_000)
        collect.collect("api", 1001)
        self.assertEqual(collect.OUTPUT.stat().st_size, size)
        self.assertEqual(sum(e.get("event") == "quota_exceeded" for e in self.events()), 1)
        self.sources.return_value = [("web", [(3600, "fetch failed")])]
        collect.collect("api", 3601)
        self.assertEqual(self.events()[-1]["message"], "fetch failed")
        self.assertFalse(json.loads(collect.STATE.read_text())["limited"])

    def test_missing_container_does_not_stop_backups_or_disclose_exceptions(self):
        def unavailable():
            raise FileNotFoundError("secret")
            yield
        self.sources.return_value = [
            ("sonic", unavailable()), ("backup", [(3602, "Verified hourly/private-name")]),
        ]
        collect.collect("data", 3605)
        self.assertIn("Verified hourly backup", collect.OUTPUT.read_text())
        self.assertIn("source_pending", collect.OUTPUT.read_text())
        self.assertNotIn("secret", collect.OUTPUT.read_text())
        self.assertNotIn("private-name", collect.OUTPUT.read_text())

    def test_no_replay_after_rotation_or_backwards_clock(self):
        collect.OUTPUT.write_bytes(b"a" * 4_000_000)
        collect.collect("api", 1000)
        collect.collect("api", 999)
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(collect.OUTPUT.with_suffix(".previous").stat().st_size, 4_000_000)
