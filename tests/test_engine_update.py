import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import engine_update as updates
from engine import AriaEngine, get_aria2_path
from options import defaults


def release(version="1.40.0", checksum="a" * 64):
    item = updates.Release(version, 1, 100, checksum)
    return {
        "tag_name": "release-" + version,
        "draft": False,
        "prerelease": False,
        "assets": [
            {
                "name": item.name + ".zip",
                "state": "uploaded",
                "size": item.size,
                "digest": "sha256:" + checksum,
                "browser_download_url": item.url,
            }
        ],
    }


def check(data, current="1.37.0"):
    with patch.object(updates, "fetch", return_value=json.dumps(data).encode()):
        return updates.check_latest(current)


class EngineUpdateTests(unittest.TestCase):
    def test_only_new_stable_windows_builds(self):
        self.assertIsNone(check(release("1.37.0")))
        self.assertIsNone(check(release("1.9.0")))
        self.assertEqual(check(release("1.40.0")).version, "1.40.0")
        for change in ({"draft": True}, {"prerelease": True}, {"tag_name": "beta"}, {"assets": []}):
            with self.assertRaises(updates.UpdateError):
                check(dict(release(), **change))
        for fields in (
            {"name": "other.zip"},
            {"digest": None},
            {"size": updates.MAX_ZIP + 1},
            {"browser_download_url": "https://example.com/aria2.zip"},
        ):
            data = release()
            data["assets"][0].update(fields)
            with self.assertRaises(updates.UpdateError):
                check(data)

    def test_bad_download_preserves_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "updates"
            root.mkdir()
            marker = root / "selected.json"
            marker.write_text("previous")
            item = check(release())
            with (
                patch.object(updates, "fetch", return_value=b"x" * 100),
                self.assertRaises(updates.UpdateError),
            ):
                updates.prepare(tmp, item)
            self.assertEqual(marker.read_text(), "previous")
            self.assertEqual(list(root.iterdir()), [marker])

    def test_zip_is_not_extracted_wholesale(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            z.writestr("../aria2c.exe", b"x")
        data = stream.getvalue()
        item = updates.Release("1.40.0", 1, len(data), hashlib.sha256(data).hexdigest())
        with self.assertRaises(updates.UpdateError):
            updates.unpack(item, data)

    def test_install_verified_package_and_activate_only_at_next_launch(self):
        # Use the real archive already verified by the build. No CI network calls.
        blob = (Path(get_aria2_path()).parent / "aria2.zip").read_bytes()
        version = updates.BUNDLED_VERSION
        item = updates.Release(version, 1, len(blob), updates.BUNDLED_ZIP_SHA)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = dict(defaults(), default_dir=tmp)
            running = AriaEngine(tmp, cfg)
            try:
                running.start()
                original = running.proc
                with patch.object(updates, "fetch", return_value=blob):
                    updates.prepare(tmp, item)
                self.assertIs(running.proc, original)
                self.assertTrue(running.is_running())
                self.assertIsNone(updates.selected(tmp))
            finally:
                running.stop(force=True)
            with patch.object(updates, "BUNDLED_VERSION", "1.36.0"):
                saved = updates.selected(tmp)
                self.assertEqual(saved[0], version)
                new = AriaEngine(tmp, cfg)
                try:
                    new.start()
                    self.assertEqual(new.proc.args[0], saved[1])
                    self.assertEqual(new.version, version)
                finally:
                    new.stop(force=True)
                Path(saved[1]).write_bytes(b"damaged")
                fallback = AriaEngine(tmp, cfg)
                try:
                    fallback.start()
                    self.assertTrue(fallback.update_warning)
                    self.assertEqual(fallback.proc.args[0], get_aria2_path())
                finally:
                    fallback.stop(force=True)

    def test_failed_launch_falls_back_to_bundled(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = AriaEngine(tmp, defaults())
            with (
                patch.object(updates, "selected", return_value=("1.41.0", "test-only.exe")),
                patch.object(engine, "_launch", side_effect=[OSError("failed"), None]) as launch,
            ):
                engine.start()
                self.assertEqual(launch.call_args.args[0], get_aria2_path())
                self.assertTrue(engine.update_warning)
