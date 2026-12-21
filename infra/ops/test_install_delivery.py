"""Verify the operator handoff with an isolated fixture and no network."""

from contextlib import nullcontext
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import install_delivery as delivery
import lifecycle


ACCOUNT = "123456789012"
BUCKET = f"vozzify-delivery-{ACCOUNT}"
PRODUCTION = dict(account=ACCOUNT, mode="public", webHosting="lightsail")
KEY = "/vozzify/production/DeliveryKeyId"
SECRET = "/vozzify/production/DeliverySecret"


class DeliveryInstall(unittest.TestCase):
    def test_operator_reconciles_delivery_only_after_public_lightsail_deploy(self):
        with patch.object(lifecycle.control, "exclusive", side_effect=lambda _: nullcontext()), \
                patch.object(lifecycle.Path, "is_file", return_value=True), \
                patch.object(lifecycle, "deploy"), patch.object(lifecycle.log_hosts, "reconcile"), \
                patch.object(delivery, "reconcile") as reconcile, \
                patch.object(sys, "argv", ["cli", "deploy"]):
            for config in (PRODUCTION | {"mode": "restore"}, PRODUCTION | {"webHosting": "cloudfront"}):
                with patch.object(lifecycle, "settings", return_value=config):
                    lifecycle.main()
            reconcile.assert_not_called()
            with patch.object(lifecycle, "settings", return_value=PRODUCTION):
                lifecycle.main()
            reconcile.assert_called_once_with()

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(delivery, "ROOT", self.root))
        files = self.root / "delivery"
        files.mkdir()
        for name in ("apply.sh", "receive.py", "vozzify-delivery.timer",
                     "vozzify-delivery.service", "install.sh", ".env", "test_apply.py"):
            (files / name).write_text(name)
        self.settings = self.enterContext(patch.object(delivery, "settings", return_value=PRODUCTION))
        self.outputs = self.enterContext(patch.object(delivery, "outputs", return_value={"deliveryBucket": BUCKET}))
        self.parameters = [dict(Type="SecureString", Name=SECRET, Value="a" * 40),
                           dict(Type="SecureString", Name=KEY, Value="B" * 20)]
        self.objects = {}
        self.writes = []
        self.aws = self.enterContext(patch.object(delivery, "aws", side_effect=self.storage))
        self.connection = self.enterContext(patch.object(delivery, "connection", return_value=nullcontext("ssh")))
        self.send = self.enterContext(patch.object(delivery, "remote"))

    def storage(self, service, operation, *args):
        if service == "ssm":
            self.assertEqual(operation, "get-parameters")
            self.assertEqual(args, ("--with-decryption", "--names", KEY, SECRET))
            return {"Parameters": self.parameters}
        self.assertEqual(service, "s3api")
        options = dict(zip(args[::2], args[1::2], strict=True))
        self.assertEqual(options["--bucket"], BUCKET)
        self.assertEqual(options["--expected-bucket-owner"], ACCOUNT)
        if operation == "list-objects-v2":
            self.assertEqual(options["--prefix"], "production/")
            self.assertEqual(options["--delimiter"], "/")
            return {"Contents": [{"Key": name} for name in self.objects]} if self.objects else {}
        self.assertEqual(operation, "put-object")
        self.assertEqual(options["--if-none-match"], "*")
        self.assertEqual(options["--server-side-encryption"], "AES256")
        key = options["--key"]
        self.assertNotIn(key, self.objects)
        self.writes.append(key)
        self.objects[key] = Path(options["--body"]).read_bytes()
        return {}

    def test_only_seeds_missing_state_and_does_not_reset_a_release(self):
        delivery.reconcile()
        self.assertEqual(self.objects, {"production/desired.json": b"{}", "production/current.json": b'{"sha":null}'})
        self.writes.clear()
        self.objects["production/current.json"] = b"existing"
        self.objects["production/desired.json"] = b"pending"
        delivery.reconcile()
        self.assertFalse(self.writes)
        del self.objects["production/desired.json"]
        delivery.reconcile()
        self.assertEqual(self.writes, ["production/desired.json"])
        self.assertEqual(self.objects["production/current.json"], b"existing")

    def test_sends_only_the_receiver_files_and_restricted_key_to_the_api(self):
        delivery.reconcile()
        self.connection.assert_called_once_with("api")
        host, command = self.send.call_args.args
        self.assertEqual(host, "ssh")
        self.assertIn("bash install.sh " + BUCKET, command)
        self.assertIn("mktemp -d /run/", command)
        self.assertNotIn("a" * 40, command)
        self.assertNotIn("initialize api", command)
        subprocess.run(["bash", "-n", "-c", command], check=True)
        with tarfile.open(fileobj=io.BytesIO(self.send.call_args.kwargs["input"])) as archive:
            self.assertEqual(set(archive.getnames()), {"apply.sh", "receive.py", "vozzify-delivery.timer",
                                                     "vozzify-delivery.service", "install.sh", "credentials"})
            self.assertEqual(archive.getmember("credentials").mode, 0o600)
            self.assertEqual(archive.extractfile("credentials").read(),
                             f"[default]\naws_access_key_id = {'B'*20}\naws_secret_access_key = {'a'*40}\n".encode())

    def test_invalid_target_never_reaches_storage_or_ssh(self):
        for change in (dict(mode="restore"), dict(webHosting="cloudfront"), dict(account="000000000000")):
            self.settings.return_value = PRODUCTION | change
            with self.assertRaises(SystemExit):
                delivery.reconcile()
        self.settings.return_value = PRODUCTION
        self.outputs.return_value = {"deliveryBucket": "vozzify-pg-backup"}
        with self.assertRaises(SystemExit):
            delivery.reconcile()
        self.aws.assert_not_called()
        self.connection.assert_not_called()

    def test_invalid_keys_and_symlinks_never_leave_the_operator(self):
        for change in (dict(Type="String"), dict(Value="a" * 40 + "\n"), dict(Name="other")):
            self.parameters[0] = dict(Type="SecureString", Name=SECRET, Value="a" * 40) | change
            with self.assertRaisesRegex(SystemExit, "credentials"):
                delivery.reconcile()
        receiver = self.root / "delivery" / "receive.py"
        receiver.unlink()
        receiver.symlink_to(".env")
        with self.assertRaisesRegex(SystemExit, "regular delivery file"):
            delivery.reconcile()
        self.assertFalse(self.writes)
        self.connection.assert_not_called()
