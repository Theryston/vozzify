"""Verify production selection without contacting AWS or modifying the checkout."""

import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import call, patch

import production_plan as delivery


BUCKET = "vozzify-delivery-123456789012"
BASE = "a" * 40
BEFORE = "b" * 40
HEAD = "c" * 40


class Selection(unittest.TestCase):
    def test_images_track_consumed_workspaces_and_build_inputs(self):
        for app in ("api", "web"):
            other = "api" if app == "web" else "web"
            for path in (
                f"apps/{app}/Dockerfile", f"apps/{app}/src/index.ts",
                f".github/workflows/{app}-image.yml", "packages/contracts/src/users.ts",
                "package.json", "nub.lock", "tsconfig.base.json", ".node-version",
            ):
                with self.subTest(app=app, path=path):
                    self.assertTrue(delivery.affects_image(path, app))
            for path in (
                f"apps/{other}/src/index.ts", f"apps/{app}/README.md",
                "apps/api/test/smoke.ts", "apps/web/e2e/login.ts", "docs/adr/0010.md",
                "apps/api/src/users.spec.ts", "apps/web/lib/cache.test.ts",
                "apps/music-catalog/src/index.ts", "infra/sst.config.ts",
            ):
                with self.subTest(app=app, path=path):
                    self.assertFalse(delivery.affects_image(path, app))
            self.assertEqual(delivery.affects_image("packages/design-tokens/src/index.ts", app), app == "web")

    def test_first_rollout_requires_both_images_and_infrastructure(self):
        with patch.object(delivery, "deployed_sha", return_value=None):
            self.assertEqual(delivery.plan(BUCKET, HEAD, BEFORE), dict(api=True, web=True, infra=True))

    def test_failed_or_superseded_push_does_not_lose_pending_service_changes(self):
        with patch.object(delivery, "deployed_sha", return_value=BASE), \
                patch.object(delivery, "changed", side_effect=[
                    {"apps/api/drizzle/003.sql", "apps/web/app/page.tsx"}, {"apps/web/app/page.tsx"},
                ]) as changes:
            self.assertEqual(delivery.plan(BUCKET, HEAD, BEFORE), dict(api=True, web=True, infra=False))
            self.assertEqual(changes.call_args_list, [call(BASE, HEAD), call(BEFORE, HEAD)])

    def test_validate_infra_reverts_even_with_no_application_changes(self):
        with patch.object(delivery, "deployed_sha", return_value=BASE), \
                patch.object(delivery, "changed", side_effect=[set(), {"infra/delivery.ts"}]):
            self.assertEqual(delivery.plan(BUCKET, HEAD, BEFORE), dict(api=False, web=False, infra=True))

    def test_cross_app_renames_and_unusual_names_are_unambiguous(self):
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)), \
                patch.object(subprocess, "check_output", return_value=b"apps/api/a\nb.ts\0apps/web/b.ts\0") as diff:
            self.assertEqual(delivery.changed(BASE, HEAD), {"apps/api/a\nb.ts", "apps/web/b.ts"})
            self.assertIn("--no-renames", diff.call_args.args[0])
            self.assertIn("-z", diff.call_args.args[0])

    def test_disabled_history_or_zero_before_forces_a_full_rebuild(self):
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
            self.assertIsNone(delivery.changed(BASE, HEAD))
            self.assertIsNone(delivery.changed("0" * 40, HEAD))
            with self.assertRaises(ValueError):
                delivery.changed("--not-a-sha", HEAD)


class ProductionReceipt(unittest.TestCase):
    def read(self, state):
        def get_object(args, **kwargs):
            self.assertEqual(args[args.index("--key") + 1], "production/current.json")
            Path(args[-1]).write_text(json.dumps(state))
            return subprocess.CompletedProcess(args, 0)

        with patch.object(subprocess, "run", side_effect=get_object):
            return delivery.deployed_sha(BUCKET)

    def test_only_initial_and_valid_states_are_accepted(self):
        self.assertIsNone(self.read({"sha": None}))
        self.assertEqual(self.read({"sha": BASE, "api": "existing"}), BASE)
        for bad in ("main", "--stat", "123", 0, False):
            with self.assertRaises(ValueError):
                self.read({"sha": bad})
        with self.assertRaises(ValueError):
            delivery.deployed_sha("untrusted")

    def test_missing_state_bootstraps_but_access_errors_stop_the_workflow(self):
        with patch.object(subprocess, "run") as aws:
            aws.return_value = subprocess.CompletedProcess([], 254, stderr=b"(NoSuchKey)")
            self.assertIsNone(delivery.deployed_sha(BUCKET))
            aws.return_value = subprocess.CompletedProcess([], 254, stderr=b"(AccessDenied)")
            with self.assertRaises(subprocess.CalledProcessError):
                delivery.deployed_sha(BUCKET)
