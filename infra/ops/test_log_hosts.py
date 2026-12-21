"""Check the production log deployment without AWS, sudo or the Docker socket."""

from contextlib import nullcontext
import io
import json
import subprocess
import sys
import tarfile
import unittest
from unittest.mock import patch

import lifecycle
import log_hosts


class LogInstallTests(unittest.TestCase):
    def test_only_host_specific_credentials_and_expected_files_are_uploaded(self):
        def read(*args):
            self.assertEqual(args[-2:], ("/vozzify/production/ApiLogsKeyId",
                                         "/vozzify/production/ApiLogsSecret"))
            return {"Parameters": [
                dict(Type="SecureString", Name=args[-1], Value="a" * 40),
                dict(Type="SecureString", Name=args[-2], Value="A" * 20),
            ]}
        with patch.object(log_hosts, "aws", side_effect=read), \
                patch.object(log_hosts, "connection", return_value=nullcontext("ssh")), \
                patch.object(log_hosts, "remote") as send:
            log_hosts.install("api")
        self.assertNotIn("a" * 40, send.call_args.args[1])
        archive = io.BytesIO(send.call_args.kwargs["input"])
        with tarfile.open(fileobj=archive) as files:
            self.assertEqual(set(files.getnames()), {"credentials", *log_hosts.FILES})
            self.assertEqual(files.getmember("credentials").mode, 0o600)
            self.assertIn(b"a" * 40, files.extractfile("credentials").read())
            subprocess.run(["bash", "-n"], input=files.extractfile("install.sh").read(), check=True)

    def test_incomplete_or_unsafe_keys_never_reach_the_installer(self):
        with patch.object(log_hosts, "aws", return_value={"Parameters": []}):
            with self.assertRaises(SystemExit):
                log_hosts.bundle("data")
        with self.assertRaises(ValueError):
            log_hosts.install("unknown")

    def test_runtime_cannot_read_docker_socket_or_unfiltered_messages(self):
        config = subprocess.check_output([
            "docker", "compose", "-f", str(log_hosts.ROOT / "logging/compose.yaml"),
            "config", "--format", "json",
        ])
        agent = json.loads(config)["services"]["fluent-bit"]
        self.assertIn("@sha256:", agent["image"])
        self.assertEqual(agent["user"], "65532:65532")
        self.assertTrue(agent["read_only"])
        self.assertEqual(agent["cap_drop"], ["ALL"])
        self.assertNotIn("ports", agent)
        mounts = {v["target"]: v for v in agent["volumes"]}
        self.assertEqual(set(mounts), {"/config/fluent-bit.conf", "/config/parser.conf", "/credentials",
                                       "/feed", "/state"})
        self.assertEqual([k for k, v in mounts.items() if not v.get("read_only")], ["/state"])
        self.assertNotIn("docker.sock", config.decode())
        files = log_hosts.ROOT / "logging"
        service = (files / "vozzify-log-source.service").read_text()
        self.assertNotIn("Group=65532", service)
        self.assertIn('-g 65532 -m 2750 "$state/feed"', (files / "install.sh").read_text())

    def test_reconcile_cli_only_on_new_install_or_public_release(self):
        self.enterContext(patch.object(lifecycle.control, "exclusive", side_effect=lambda _: nullcontext()))
        self.enterContext(patch.object(lifecycle.Path, "is_file", return_value=True))
        self.enterContext(patch.object(lifecycle, "up"))
        self.enterContext(patch.object(lifecycle, "deploy"))
        for action, mode, expected in [
            ("up", "restore", True), ("up", "public", False),
            ("deploy", "restore", False), ("deploy", "public", True),
        ]:
            with patch.object(lifecycle, "settings", return_value={"mode": mode}), \
                    patch.object(log_hosts, "reconcile") as reconcile, \
                    patch.object(sys, "argv", ["cli", action]):
                lifecycle.main()
                self.assertEqual(reconcile.called, expected)
