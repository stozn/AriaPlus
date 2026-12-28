import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QLockFile

import app_update
import native
from engine_update import UpdateError
from migration import import_profile
from service import load_json

DATA = b"example"


def release(installed=True):
    package = app_update.Package("5.0.0", installed, len(DATA), hashlib.sha256(DATA).hexdigest())
    asset = dict(
        state="uploaded",
        name=package.name,
        size=package.size,
        digest="sha256:" + package.checksum,
        browser_download_url=package.url,
    )
    return dict(tag_name="v5.0.0", prerelease=False, draft=False, assets=[asset])


def check(data, installed=True, current="1.5.0"):
    with patch("app_update.fetch", return_value=json.dumps(data).encode()):
        return app_update.check_latest(installed, current)


class DistributionTests(unittest.TestCase):
    def test_edition_selects_matching_package_only(self):
        self.assertIsNone(check(release(), current="5.0.0"))
        self.assertIsNone(check(release(), current="11.0.0"))
        self.assertEqual(check(release()).name, "AriaPlus-5.0.0-Setup.exe")
        self.assertEqual(check(release(False), False).name, "AriaPlus-5.0.0-Portable.zip")
        for bad in [dict(prerelease=True), dict(draft=True), dict(tag_name="../5"), dict(assets=[])]:
            with self.assertRaises(UpdateError):
                check(dict(release(), **bad))
        for bad in [dict(size=-1), dict(digest=None), dict(browser_download_url="https://example.org/")]:
            data = release()
            data["assets"][0].update(bad)
            with self.assertRaises(UpdateError):
                check(data)
        with self.assertRaises(UpdateError):
            check(release(False))

    def test_update_checks_download_and_rechecks_before_launch(self):
        package = check(release())
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("app_update.fetch", side_effect=[b"corrupt", DATA]) as fetch,
            patch("app_update.subprocess.Popen") as start,
        ):
            with self.assertRaises(UpdateError):
                app_update.prepare(folder, package)
            path = app_update.prepare(folder, package)
            self.assertEqual(app_update.prepare(folder, package), path)
            self.assertEqual(fetch.call_count, 2)
            start.assert_not_called()
            app_update.launch(folder, package)
            self.assertIn("/UPDATE", start.call_args.args[0])
            path.write_bytes(b"changed")
            with self.assertRaises(UpdateError):
                app_update.launch(folder, package)
            with self.assertRaises(UpdateError):
                app_update.launch(folder, check(release(False), False))
            start.assert_called_once()

    def test_host_and_desktop_use_same_profile_without_host_creating_it(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, LOCALAPPDATA=folder),
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(Path(folder) / "AriaPlus.exe")),
        ):
            base = Path(folder)
            self.assertEqual(native.data_path(), base / "data")
            (base / "installed.flag").touch()
            profile = base / "AriaPlus/profile"
            self.assertEqual(native.data_path(host=True), profile)
            self.assertFalse(profile.exists())
            self.assertEqual(native.data_path(), profile)
            self.assertTrue(profile.is_dir())

    def test_import_only_profile_files_and_keep_original(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / "portable/data"
            engine = source / "engine_data"
            engine.mkdir(parents=True)
            cfg = b'{"max_active":7, "bridge_token":"old", "browser_enabled":false}'
            (source / "config.json").write_bytes(cfg)
            (source / "meta.json").write_bytes(b'{"gid":{"cookie":"secret","name":"test"}}')
            (source / "browser.session").touch()
            (engine / "updates").mkdir()
            (engine / "aria2.session").write_bytes(b"old")
            (engine / "aria2.pending").write_bytes(b"https://example.org/\n  header=Cookie: x\n  dir=D:/\n")
            target = base / "profile"
            import_profile(source.parent, target)
            self.assertEqual((source / "config.json").read_bytes(), cfg)
            self.assertTrue((engine / "aria2.pending").exists())
            config = load_json(target / "config.json")
            self.assertFalse(config["browser_enabled"])
            self.assertNotIn("bridge_token", config)
            self.assertEqual(config["max_active"], 7)
            self.assertEqual(load_json(target / "meta.json"), {"gid": {"name": "test"}})
            self.assertFalse((target / "browser.session").exists())
            self.assertFalse((target / "engine_data/updates").exists())
            self.assertEqual(
                (target / "engine_data/aria2.session").read_bytes(), b"https://example.org/\n  dir=D:/\n"
            )
            with self.assertRaises(ValueError):
                import_profile(source, target)

    def test_import_rejects_busy_or_invalid_profile_without_partial_files(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            target = source / "profile"
            (source / "config.json").write_text("{}")
            lock = QLockFile(str(source / "desktop.lock"))
            self.assertTrue(lock.tryLock(0))
            try:
                with self.assertRaisesRegex(ValueError, "退出旧版"):
                    import_profile(source, target)
            finally:
                lock.unlock()
            (source / "meta.json").write_text('{"gid":1}')
            with self.assertRaises(ValueError):
                import_profile(source, target)
            self.assertFalse(target.exists())
