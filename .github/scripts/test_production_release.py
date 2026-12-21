"""Exercise the deployment handoff without granting AWS or GitHub access."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import production_release as release


ENV = dict(GITHUB_REPOSITORY="Theryston/vozzify", GITHUB_EVENT_NAME="push",
           GITHUB_REF="refs/heads/main", GITHUB_SHA="a"*40, GITHUB_RUN_ID="12",
           GITHUB_RUN_ATTEMPT="2", DELIVERY_BUCKET="vozzify-delivery-123456789012",
           API_DIGEST="sha256:"+"f"*64, WEB_DIGEST="")


class Production(unittest.TestCase):
    def test_only_validated_main_builds(self):
        for key, bad in dict(GITHUB_REPOSITORY="other/vozzify", GITHUB_EVENT_NAME="pull_request",
                             GITHUB_REF="refs/heads/dev", GITHUB_SHA="HEAD", API_DIGEST="latest",
                             GITHUB_RUN_ATTEMPT="../", DELIVERY_BUCKET="backups").items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                release.request(ENV | {key: bad})
        with self.assertRaises(ValueError):
            release.request(ENV | {"API_DIGEST": ""})
        self.assertEqual(release.request(ENV)["web"], "-")

    def test_superseded_push_does_not_submit(self):
        with patch.dict(os.environ, ENV), patch.object(release, "publish") as send, \
                patch.object(release.subprocess, "check_output", return_value="b"*40):
            release.main()
            send.assert_not_called()

    def test_accepts_only_a_successful_matching_receipt(self):
        request = release.request(ENV)
        with tempfile.TemporaryDirectory() as directory, patch.object(release.subprocess, "run") as run:
            path = Path(directory, "receipt")
            run.return_value.returncode = 0
            path.write_text(json.dumps(request | {"status": "success"}))
            release.wait_for_host(ENV["DELIVERY_BUCKET"], request, path)
            self.assertIn("production/results/12-2.json", run.call_args.args[0])
            for delta in ({"status": "rollback_failed"}, {"status": "failed"}, {"sha": "b"*40},
                          {"api": "-"}, {"run": "12-1"}):
                path.write_text(json.dumps(request | {"status": "success"} | delta))
                with self.assertRaises(SystemExit):
                    release.wait_for_host(ENV["DELIVERY_BUCKET"], request, path)

    def test_missing_receipt_never_means_success(self):
        with patch.object(release.subprocess, "run") as run, patch.object(release.time, "sleep"), \
                patch.object(release.time, "monotonic", side_effect=[10, 11, 2000]):
            run.return_value.returncode = 1
            run.return_value.stderr = b"AccessDenied"
            with self.assertRaisesRegex(SystemExit, "Timed out"):
                release.wait_for_host(ENV["DELIVERY_BUCKET"], release.request(ENV), Path("missing"))
