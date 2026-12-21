"""Verify the release boundary and private routes without contacting AWS."""
import contextlib
import io
import ipaddress
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import peer
import release
import verify


class DeploymentGuards(unittest.TestCase):
    def test_never_accepts_a_tag_or_command_as_a_digest(self):
        digest = "sha256:" + "a" * 64
        self.assertEqual(release.pinned(digest), release.IMAGE + "@" + digest)
        for value in ("latest", digest + "; echo unsafe", digest[:-1]):
            with self.assertRaises(ValueError):
                release.pinned(value)

    def test_only_complete_private_integration_files_are_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "values"
            template = (release.ROOT / "hosts/integrations.env.example").read_text()
            mandatory = template.split("# Include the R2")[0]
            body = "".join(line + "fixture$literal\n" for line in mandatory.splitlines()
                           if line.endswith("="))
            body += "S3_PRIVATE_BUCKET=private-fixture\n"
            path.write_text(body)
            path.chmod(0o600)
            self.assertEqual(release.validate_env(path), body.encode())
            path.chmod(0o644)
            with self.assertRaises(SystemExit):
                release.validate_env(path)
            path.chmod(0o600)
            alias = path.with_suffix(".link")
            alias.symlink_to(path)
            with self.assertRaises(SystemExit):
                release.validate_env(alias)
            for value in ("", body + "UNEXPECTED=1", body + "S3_REGION=extra",
                          body + "PROXY_HOST=${MISSING}", body + "PROXY_USERNAME="):
                path.write_text(value)
                with self.assertRaises(SystemExit):
                    release.validate_env(path)

    def test_unsafe_transitions_refused_before_ssh(self):
        for mode, action in (("restore", "activate"), ("preview", "public"),
                             ("preview", "activate"), ("missing", "release")):
            with patch.object(release, "settings", return_value={"mode": mode}), \
                    patch.object(release, "connection") as connect, \
                    patch.object(sys, "argv", ["release.py", action]), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                release.main()
            connect.assert_not_called()

    def test_only_active_matching_peer_is_used(self):
        ip = ipaddress.IPv4Address("172.26.1.12")
        target = dict(VpcPeeringConnectionId="pcx-example", State="active",
                      DestinationCidrBlock="172.26.0.0/16")
        ignored = [target | {"State": "blackhole"}, target | {"DestinationCidrBlock": "10.0.0.0/8"},
                   {"DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-test"}]
        self.assertIsNone(peer.find_peer(ignored, ip))
        self.assertEqual(peer.find_peer(ignored + [target], ip), "pcx-example")

    def test_restore_requires_one_operator_only_and_no_public_web_ports(self):
        config = dict(sshIp="192.0.2.42", mode="restore")
        port = dict(state="open", fromPort=22, toPort=22, protocol="tcp", cidrs=["192.0.2.42/32"])
        with patch.object(verify, "aws", return_value={"portStates": [port]}):
            verify.firewall("api", config)
        for changes in ({"ipv6Cidrs": ["::/0"]}, {"toPort": 5432},
                        {"cidrs": ["0.0.0.0/0"]}, {"fromPort": 443}):
            with patch.object(verify, "aws", return_value={"portStates": [port | changes]}), \
                    self.assertRaises(SystemExit):
                verify.firewall("data", config)


if __name__ == "__main__":
    unittest.main()
