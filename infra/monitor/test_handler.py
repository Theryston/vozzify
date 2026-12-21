import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from handler import ensure_fresh


NOW = datetime(2026, 12, 21, 0, 5, tzinfo=timezone.utc)


def entry(minutes, size=20, suffix="dump"):
    return {
        "Key": f"hourly/test.{suffix}",
        "LastModified": NOW - timedelta(minutes=minutes),
        "Size": size,
    }


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.s3 = Mock()
        self.pages = self.s3.get_paginator.return_value.paginate

    def test_accepts_exact_boundary_on_a_later_page(self):
        self.pages.return_value = [{}, {"Contents": [entry(200), entry(75)]}]
        ensure_fresh(self.s3, "backup-bucket", NOW)
        self.s3.get_paginator.assert_called_once_with("list_objects_v2")
        self.pages.assert_called_once_with(Bucket="backup-bucket", Prefix="hourly/")
        self.s3.get_object.assert_not_called()

    def test_missing_old_or_invalid_objects_fail_the_invocation(self):
        for entries in [[], [entry(75.01)], [entry(0, 0)], [entry(1, suffix="partial")]]:
            with self.subTest(entries=entries):
                self.pages.return_value = [{"Contents": entries}]
                with self.assertRaisesRegex(RuntimeError, "75 minutes"):
                    ensure_fresh(self.s3, "backup-bucket", NOW)

    def test_s3_failure_reaches_the_invocation_alarm(self):
        self.pages.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            ensure_fresh(self.s3, "backup-bucket", NOW)
