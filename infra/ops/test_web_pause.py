"""Exercise the shared web/API host boundary during restore and shutdown."""

from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import unittest
from unittest.mock import patch

import archive
import manual


class WebPause(unittest.TestCase):
    def setUp(self):
        self.running = {"api", "web", "caddy", "web-redis"}
        self.operations = []
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.object(archive, "locked", side_effect=nullcontext))
        self.enterContext(patch.object(archive, "remote"))
        self.enterContext(patch.object(manual, "remote"))
        self.enterContext(patch.object(archive, "api_compose", side_effect=self.compose))
        self.retain = self.enterContext(patch.object(
            archive, "retain", return_value={"postgres": "old.dump", "redis": "old.rdb"}))
        self.database = self.enterContext(patch.object(manual, "database"))

    def compose(self, role, action):
        self.assertEqual(role, "api")
        verb, *names = action.split()
        if verb == "ps":
            return [name.encode() for name in self.running]
        self.operations.append(action)
        if verb == "stop":
            self.running.difference_update(names)
        else:
            self.assertEqual(verb, "start")
            self.running.update(names)

    def run_operation(self, command):
        if command == "down":
            archive.prepare({"bucket": "vozzify-pg-test"})
        else:
            manual.pause_and_replace("api", "data", "vozzify-pg-test", "a" * 32)

    def test_stop_proxy_then_web_then_api_and_keep_them_off_on_success(self):
        for action in ("down", "restore"):
            with self.subTest(action=action):
                self.running.update({"web", "caddy", "api"})
                self.operations.clear()
                self.run_operation(action)
                self.assertEqual(self.operations, ["stop caddy", "stop web", "stop api"])
                self.assertEqual(self.running, {"web-redis"})

    def test_failed_backup_recovers_web_and_only_originally_running_services(self):
        self.retain.side_effect = SystemExit("failed backup")
        self.running.remove("caddy")
        for action in ("down", "restore"):
            with self.subTest(action=action):
                self.operations.clear()
                with self.assertRaisesRegex(SystemExit, "failed backup"):
                    self.run_operation(action)
                self.assertEqual(self.operations, ["stop web", "stop api", "start api web"])
                self.assertEqual(self.running, {"api", "web", "web-redis"})
        self.database.assert_not_called()

    def test_ambiguous_swap_keeps_web_paused(self):
        self.database.side_effect = SystemExit("connection interrupted")
        with self.assertRaisesRegex(SystemExit, "connection interrupted"):
            self.run_operation("restore")
        self.assertEqual(self.running, {"web-redis"})


if __name__ == "__main__":
    unittest.main()
