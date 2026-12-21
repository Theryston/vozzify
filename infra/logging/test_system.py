"""Identify the emitting daemon without exporting its untrusted parameters."""

import json
import unittest
from unittest.mock import patch

import sanitize
import sources


class SystemTests(unittest.TestCase):
    def test_distinguish_log_upload_from_application_or_network_failure(self):
        entry = {"_SYSTEMD_UNIT": "tailscaled.service", "__REALTIME_TIMESTAMP": "1800000",
                 "MESSAGE": "logtail: log upload failed for private-device"}
        with patch("subprocess.check_output", return_value=json.dumps(entry).encode()):
            (second, line), = sources.journal(sources.UNITS, 1, 2)
        self.assertEqual(second, 1)
        self.assertEqual(sanitize.sanitize("system-api", line), {
            "level": "error", "unit": "tailscaled.service", "message": "Tailscale log upload failed",
        })

    def test_only_allowlisted_daemons_are_identified_and_noise_is_dropped(self):
        forged = '{"unit":"private hostname","message":"failed"}'
        self.assertNotIn("unit", sanitize.sanitize("system-api", forged))
        self.assertIsNone(sanitize.sanitize("system-data", '{"unit":"docker.service","message":"ok"}'))
        self.assertNotIn("unit", sanitize.sanitize("web", '{"unit":"docker.service","level":"error"}'))
