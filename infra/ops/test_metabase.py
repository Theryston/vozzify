"""Exercise the analytics boundary without contacting AWS or reading live credentials."""

import importlib.util
from pathlib import Path
import re
import subprocess
import unittest
from unittest.mock import patch

import archive
import manual
import metabase

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("host_settings", ROOT / "hosts/settings.py")
hosts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosts)


class Reporting(unittest.TestCase):
    def test_listener_is_opt_in_and_does_not_expand_restore_access(self):
        values = dict(HOST_ROLE="data", API_IP="172.26.0.1", DATA_IP="172.26.0.2",
                      PRIVATE_IP="172.26.0.2", POSTGRES_USER="vozzify", POSTGRES_DB="vozzify",
                      POSTGRES_PASSWORD="a"*64, SONIC_PASSWORD="b"*64, REDIS_PASSWORD="c"*64,
                      RESTORE_CLIENT_IP="100.74.0.1")
        self.assertNotIn("5436", hosts.ingress(values, False))
        values["METABASE_CLIENT_IP"] = "100.74.0.2"
        hosts.validate(values)
        guard = hosts.ingress(values, False)
        self.assertIn('iifname "tailscale0" ip saddr 100.74.0.2 ip daddr 100.64.0.0/10 tcp dport 5436 return', guard)
        self.assertIn('tcp dport 5436 counter drop', guard)
        self.assertNotIn("ip saddr 100.74.0.2 ip daddr 100.64.0.0/10 tcp dport 5432", guard)
        for value in ["0.0.0.0", "100.74.0.2/24", "192.168.1.1"]:
            with self.assertRaises(SystemExit):
                hosts.validate(values | {"METABASE_CLIENT_IP": value})
            with self.assertRaises(ValueError):
                metabase.listener("ssh", value)
        subprocess.run(["bash", "-n", ROOT / "hosts/metabase-access.sh"], check=True)

    def test_encrypted_parameter_is_reused_and_password_stays_off_the_command_line(self):
        secret = "1" * 64
        response = {"Parameters": [{"Type": "SecureString", "Value": secret}]}
        with patch.object(metabase, "aws", return_value=response), patch.object(metabase, "remote") as remote:
            metabase.reader("ssh")
            self.assertEqual(remote.call_count, 2)
            self.assertNotIn(secret, remote.call_args.args[1])
            self.assertEqual(remote.call_args.kwargs["input"], (secret + "\n").encode()*2)
        with patch.object(metabase, "aws", return_value={"Parameters": []}), \
                patch.object(metabase.subprocess, "run") as run:
            password = metabase.reader_password()
            self.assertNotIn(password, str(run.call_args.args))
            self.assertIn(password.encode(), run.call_args.kwargs["input"])

    def test_reader_never_gets_schema_wide_or_authentication_grants(self):
        script = (ROOT / "ops/metabase.sql").read_text().lower()
        for forbidden in ("grant all", "all tables", "pg_read_all_data", "grant update", "grant insert",
                          "password", "secret_hash", "access_token", "lease_token", "session_id",
                          "checkout_url", "object_key", "original_filename", "refresh_token"):
            self.assertNotIn(forbidden, script)
        self.assertIn("default_transaction_read_only = on", script)
        self.assertIn("on public.users to metabase_reader", script)

    def test_protected_tables_only_expose_their_reporting_columns(self):
        sql = " ".join((ROOT / "ops/metabase.sql").read_text().lower().split())
        expected = {
            "sessions": "user_id, created_at, updated_at, expires_at",
            "accounts": "user_id, provider_id, created_at, updated_at",
            "verifications": "expires_at, created_at, updated_at",
            "push_devices": "platform, user_id, revision, active",
            "push_device_installations": "platform, user_id, revision, created_at, updated_at",
            "private_tracks": "id, user_id, duration_ms, processing_status, processing_progress, "
                              "detector_version, created_at, updated_at",
        }
        for table, fields in expected.items():
            self.assertEqual(len(re.findall(rf"public\.{table}\b", sql)), 1)
            self.assertIn(f"grant select ({fields}) on public.{table} to metabase_reader;", sql)
        self.assertIn("inhparent = 'public.events'::regclass", sql)
        self.assertIn("grant select on drizzle.__drizzle_migrations", sql)
    def test_reporting_search_path_is_specific_to_the_reader(self):
        sql = (ROOT / "ops/metabase.sql").read_text().lower()
        self.assertIn("alter role metabase_reader connection limit 17", sql)
        self.assertIn("alter role metabase_reader in database vozzify set search_path", sql)
        self.assertIn("case when pitch_curve_url is not null then '[redacted]'", sql)
        for field in ("music_mp3_url", "vocals_wav_url", "runpod_job_id", "user_agent", "ip_address"):
            self.assertNotIn(field, sql)

    def test_restore_reopens_only_the_existing_reader_after_reapplying_grants(self):
        self.assertLess(archive.CAPTURE.index("stop vozzify-metabase.service"),
                        archive.CAPTURE.index("pg_stat_activity"))
        for active in (True, False):
            with self.subTest(active=active), patch.object(manual, "remote") as remote, \
                    patch.object(manual, "retain_before_restore"), patch.object(manual, "database") as swap:
                remote.return_value.stdout = b"active\n" if active else b""
                swap.side_effect = lambda *_: self.assertEqual(remote.call_count, 1)
                manual.pause_and_replace("api", "data", "bucket", "a" * 32)
                swap.assert_called_once_with("data", "a" * 32, "swap")
                self.assertEqual(remote.call_count, 2 if active else 1)
                if active:
                    cmd = remote.call_args.args[1]
                    self.assertLess(cmd.index("ON_ERROR_STOP=1"), cmd.index("systemctl start"))
                    self.assertEqual(remote.call_args.kwargs["input"], (ROOT / "ops/metabase.sql").read_bytes())

    def test_uncertain_swap_does_not_reopen_access(self):
        with patch.object(manual, "remote") as remote, patch.object(manual, "retain_before_restore") as retain, \
                patch.object(manual, "database", side_effect=SystemExit("lost connection")):
            remote.return_value.stdout = b"active\n"
            with self.assertRaisesRegex(SystemExit, "lost connection"):
                manual.pause_and_replace("api", "data", "bucket", "a" * 32)
            self.assertEqual(remote.call_count, 1)
            retain.side_effect = SystemExit("backup failed")
            with self.assertRaisesRegex(SystemExit, "backup failed"):
                manual.pause_and_replace("api", "data", "bucket", "a" * 32)
            self.assertEqual(remote.call_args.args[1], "systemctl start vozzify-metabase.service")
