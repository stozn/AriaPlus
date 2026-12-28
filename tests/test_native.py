"""The native host must accept only framed extension operations and current sessions."""

import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import native


def frame(data):
    blob = json.dumps(data).encode()
    return struct.pack("=I", len(blob)) + blob


class NativeTests(unittest.TestCase):
    def test_only_published_extension_is_authorized(self):
        source = Path(__file__).resolve().parents[1] / "extension" / "manifest.json"
        extension = json.loads(source.read_text(encoding="utf-8"))
        allowed = native.manifest("AriaPlus.exe")["allowed_origins"]
        self.assertEqual(allowed, [native.extension_origin(extension["key"])])
        self.assertIn("nativeMessaging", extension["permissions"])
        self.assertNotIn("clipboardRead", extension["permissions"])
        self.assertEqual(native.run_host("chrome-extension://unknown/", Path(".")), 1)

    def test_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            request = frame({"action": "status"})
            for invalid in (
                b"\xff",
                request[:-1],
                struct.pack("=I", 0),
                struct.pack("=I", native.MAX_REQUEST + 1),
            ):
                self.assertEqual(native.serve(directory, io.BytesIO(invalid), io.BytesIO()), 1)
            output = io.BytesIO()
            self.assertEqual(native.serve(directory, io.BytesIO(request * 2), output), 0)
            output.seek(0)
            for _ in range(2):
                size = struct.unpack("=I", output.read(4))[0]
                self.assertEqual(json.loads(output.read(size)), {"ok": False, "error": native.OFFLINE})
            self.assertEqual(output.read(), b"")
            self.assertFalse(list(directory.iterdir()))

    def test_reject_stale_or_malformed_requests_without_forwarding(self):
        with tempfile.TemporaryDirectory() as folder, patch("native.http.client.HTTPConnection") as connect:
            directory = Path(folder)
            (directory / "desktop.lock").write_text("1\n")
            (directory / native.SESSION).write_text('{"pid":2,"secret":"test","port":12345}')
            for invalid in (
                {},
                None,
                {"action": "status"},
                {"action": "other"},
                {"action": "add", "task": {"url": "https://example.org", "proxy": "x"}},
                {"action": "add", "task": {"url": "https://example.org"}, "size": -1},
            ):
                self.assertFalse(native.forward(directory, invalid)["ok"])
            connect.assert_not_called()
