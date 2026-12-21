"""Exercise the real restore entry point with a local child in place of SSH."""
import contextlib
import hashlib
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

import cloud
import control


class RestoreStream(unittest.TestCase):
    def test_header_check_preserves_every_byte_for_the_ssh_process(self):
        payload = b"PGDMP" + bytes(range(256)) * 1024
        digest = hashlib.sha256(payload).hexdigest()
        # A Python read on the parent's stream can obscure read-ahead. The
        # real SSH client inherits the kernel file offset, just like this child.
        child = [
            sys.executable, "-c",
            "import hashlib, sys; "
            "sys.exit(hashlib.sha256(sys.stdin.buffer.read()).hexdigest() != sys.argv[1])",
            digest,
        ]
        with tempfile.TemporaryDirectory() as directory:
            dump = Path(directory) / "sample.dmp"
            dump.write_bytes(payload)
            with patch.object(sys, "argv", ["restore", str(dump)]), \
                    patch.object(sys, "path", sys.path.copy()), \
                    patch.object(cloud, "settings", return_value={"mode": "restore"}), \
                    patch.object(control, "exclusive", return_value=contextlib.nullcontext()), \
                    patch.object(cloud, "connection", return_value=contextlib.nullcontext(child)) as connect, \
                    patch.object(cloud, "remote", wraps=cloud.remote) as transfer:
                runpy.run_path(str(cloud.ROOT / "restore"), run_name="__main__")
            connect.assert_called_once_with("data")
            transfer.assert_called_once()
