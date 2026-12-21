"""Exercise the host protocol, including recovery after an uncertain deployment."""

import fcntl
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import receive

BUCKET = "vozzify-delivery-123456789012"
REQUEST = {"sha": "a"*40, "run": "123-2", "issued": 1900000000,
           "api": "sha256:"+"f"*64, "web": "-"}


class Receipt(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(receive, "STATE", root / "state.json"))
        self.enterContext(patch.object(receive, "LOCK", root / "lock"))
        self.enterContext(patch.object(receive.time, "time", return_value=REQUEST["issued"]))
        self.run = self.enterContext(patch.object(receive.subprocess, "run"))
        self.run.return_value.returncode = 0
        self.s3 = MagicMock()

    def send(self, change=None):
        receive.process(self.s3, BUCKET, REQUEST | (change or {}))

    def test_success_and_duplicate(self):
        self.send()
        self.send()
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0][-2:], [REQUEST["api"], "-"])
        self.assertEqual([c.kwargs["Key"] for c in self.s3.put_object.call_args_list],
                         ["production/current.json", "production/results/123-2.json"])
        self.assertEqual(json.loads(self.s3.put_object.call_args.kwargs["Body"]), REQUEST | {"status":"success"})

    def test_only_typed_recent_releases(self):
        for change in (dict(run="../tmp"), dict(sha="main"), dict(api="-"), dict(api="latest"),
                       dict(issued=True), dict(replace="anything"), dict(web="sha256:bad")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.send(change)
        self.send(dict(issued=REQUEST["issued"]-700))
        self.send(dict(issued=REQUEST["issued"]+90))
        receive.process(self.s3, BUCKET, {})
        self.run.assert_not_called()
        self.s3.put_object.assert_not_called()

    def test_restore_lock_defers_application(self):
        with receive.LOCK.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.send()
            self.run.assert_not_called()
        self.send()
        self.run.assert_called_once()

    def test_transport_failure_retries_only_the_receipt(self):
        self.s3.put_object.side_effect = OSError("transport")
        with self.assertRaises(OSError):
            self.send()
        self.s3.put_object.side_effect = None
        self.send()
        self.run.assert_called_once()
        self.assertTrue(json.loads(receive.STATE.read_text())["sent"])

    def test_rollback_failure_does_not_advance_production(self):
        self.run.return_value.returncode = 2
        self.send()
        self.s3.put_object.assert_called_once()
        self.assertEqual(self.s3.put_object.call_args.kwargs["Key"], "production/results/123-2.json")
        self.assertEqual(json.loads(self.s3.put_object.call_args.kwargs["Body"])["status"], "rollback_failed")

    def test_interrupted_command_never_runs_twice(self):
        self.run.side_effect = OSError("lost process")
        with self.assertRaises(OSError):
            self.send()
        self.send()
        self.run.assert_called_once()
        self.assertEqual(json.loads(self.s3.put_object.call_args.kwargs["Body"])["status"], "interrupted")

    def test_rejects_other_bucket_and_large_body(self):
        with self.assertRaises(ValueError):
            receive.poll(self.s3, "different-bucket")
        self.s3.get_object.return_value = {"Body": io.BytesIO(b" " * 2049)}
        with self.assertRaises(ValueError):
            receive.poll(self.s3, BUCKET)
        self.run.assert_not_called()

    def test_workflow_request_is_accepted_by_receiver(self):
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / ".github/scripts"), *sys.path]))
        from production_release import request
        payload = request(dict(GITHUB_SHA=REQUEST["sha"], GITHUB_REPOSITORY="Theryston/vozzify",
                               GITHUB_EVENT_NAME="push", GITHUB_REF="refs/heads/main",
                               GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="2", API_DIGEST=REQUEST["api"],
                               WEB_DIGEST="", DELIVERY_BUCKET=BUCKET))
        self.s3.get_object.return_value = {"Body": io.BytesIO(json.dumps(payload).encode())}
        receive.poll(self.s3, BUCKET)
        self.run.assert_called_once()
        self.assertEqual(payload, REQUEST)
