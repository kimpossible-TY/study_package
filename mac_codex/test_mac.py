import base64
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import mac


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        mac.ROOT = Path(temp.name)
        mac.AUTH = mac.ROOT / "keys"
        mac.AUTH.write_bytes(b"unrelated\n")
        self.obj = dict(pc="PC20", hours=1, key=base64.b64encode(
            b"\0\0\0\x0bssh-ed25519\0\0\0 " + bytes(32)).decode())

    def test_invalid(self):
        for bad in [dict(hours=9), dict(hours=True), dict(pc="pc\n"), dict(key="A"*68)]:
            with self.assertRaises(ValueError):
                mac.validate({**self.obj, **bad})

    @patch("mac.subprocess.run")
    def test_consent(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = "timeout"
        self.assertFalse(mac.approve(self.obj)["approved"])
        self.assertEqual(mac.AUTH.read_bytes(), b"unrelated\n")
        run.return_value.stdout = "승인"
        self.assertTrue(mac.approve(self.obj)["approved"])
        line = mac.AUTH.read_bytes().splitlines()[-1]
        self.assertIn(b"restrict,expiry-time=", line)
        mac.edit(remove=mac.TAG.search(line)[1])
        self.assertEqual(mac.AUTH.read_bytes(), b"unrelated\n")

    def test_expiry(self):
        mac.edit(add=b"key mac-codex-" + b"a"*32 + b"-1")
        mac.edit()
        self.assertEqual(mac.AUTH.read_bytes(), b"unrelated\n")
