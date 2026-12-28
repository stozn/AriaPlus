import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QPushButton, QTabWidget

from app import ActivationServer, MainWindow, run_desktop
from dialogs import SettingsDialog
from options import VERSION, clean_urls, connection_options, defaults, safe_name, task_options
from self_test import QS, Handler
from service import Downloads, load_json

app = QApplication.instance() or QApplication([])
app.setQuitOnLastWindowClosed(False)


def wait_for(predicate, seconds=12):
    start = time.monotonic()
    while not predicate():
        app.processEvents()
        time.sleep(0.015)
        if time.monotonic() - start > seconds:
            raise AssertionError("Timed out waiting for " + str(predicate))


class OptionsTests(unittest.TestCase):
    def test_split_and_per_server(self):
        self.assertEqual(
            connection_options(dict(split=64, max_conn_per_server=32))["max-connection-per-server"], "16"
        )
        self.assertEqual(
            connection_options(dict(split=64, max_conn_per_server=3))["max-connection-per-server"], "3"
        )
        self.assertEqual(
            connection_options(dict(split=2, max_conn_per_server=16))["max-connection-per-server"], "2"
        )

    def test_names_and_urls(self):
        self.assertEqual(safe_name("CON.txt"), "_CON.txt")
        self.assertEqual(clean_urls(["https://example.org/file;a"] * 2), ["https://example.org/file;a"])
        with self.assertRaises(ValueError):
            clean_urls(["file:///C:/example.txt"], web_only=True)
        with self.assertRaises(ValueError):
            task_options(
                defaults(), dict(urls=["https://a.example", "https://b.example"], cookie="example=1")
            )

    def test_old_meta(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "meta.json"
            path.write_text('{"old":{"cookie":"test-only","status_cache":"complete"}}')
            service = Downloads(d, defaults())
            service.flush(True)
            self.assertNotIn("cookie", load_json(path)["old"])

    def test_bad_cache_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "meta.json"
            path.write_text("{")
            with self.assertRaises(ValueError):
                Downloads(d, defaults())
            self.assertEqual(path.read_text(), "{")


class DesktopTests(unittest.TestCase):
    def test_engine_setting_and_step_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = dict(defaults(), aria2_path="C:/tools/aria2c.exe", max_active=1)
            win = MainWindow(directory, cfg, online=False)
            try:
                dlg = SettingsDialog(win, cfg)
                tabs = dlg.findChild(QTabWidget)
                tabs.setCurrentIndex(0)
                self.assertFalse(dlg.aria2_path_edit.isVisibleTo(dlg))
                buttons = tabs.currentWidget().findChildren(QPushButton, "step")
                self.assertFalse(buttons[0].isEnabled())
                buttons[1].click()
                self.assertEqual(dlg.result_settings()["max_active"], 2)
                tabs.setCurrentIndex(tabs.count() - 1)
                self.assertTrue(dlg.aria2_path_edit.isVisibleTo(dlg))
                self.assertEqual(dlg.result_settings()["aria2_path"], cfg["aria2_path"])
                reset = next(b for b in dlg.findChildren(QPushButton) if b.text() == "使用内置")
                reset.click()
                self.assertEqual(dlg.result_settings()["aria2_path"], "")
                self.assertTrue(cfg["aria2_path"])
            finally:
                win.worker.shutdown()

    def test_activation_when_named_pipes_are_denied(self):
        # An empty server name forces QLocalServer.listen to fail without
        # patching the native Qt method.
        with patch("app.activation_name", return_value=""):
            self.check_activation()

    def test_second_launch_restores_hidden_and_minimized_window(self):
        self.check_activation()

    def check_activation(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            lock = QLockFile(str(directory / "desktop.lock"))
            self.assertTrue(lock.tryLock(0))
            win = MainWindow(directory, defaults(), online=False)
            server = ActivationServer(directory, win)
            try:
                for hide in (win.hide, win.showMinimized):
                    win.show()
                    hide()
                    app.processEvents()
                    with patch("app.QMessageBox.warning") as warning:
                        self.assertEqual(run_desktop(app, directory), 0)
                        warning.assert_not_called()
                    wait_for(lambda: win.isVisible() and not win.isMinimized(), 3)
                    self.assertTrue(lock.isLocked())
                    self.assertFalse((directory / "config.json").exists())
            finally:
                server.close()
                self.assertFalse(list(directory.glob("desktop.*.wake")))
                win.hide()
                win.worker.shutdown()
                lock.unlock()

    def test_real_startup_and_single_instance(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            lock = QLockFile(str(directory / "desktop.lock"))
            self.assertTrue(lock.tryLock(0))
            self.assertEqual(run_desktop(app, directory, check_only=True), 1)
            self.assertFalse((directory / "config.json").exists())
            lock.unlock()
            self.assertEqual(run_desktop(app, directory, check_only=True), 0)
            self.assertTrue((directory / "config.json").is_file())
            self.assertTrue(lock.tryLock(0))
            lock.unlock()

    def test_bridge_and_window(self):
        srv = QS(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with tempfile.TemporaryDirectory() as d:
            cfg = dict(
                defaults(),
                bridge_port=0,
                default_dir=d,
                split=64,
                max_conn_per_server=3,
                max_active=2,
                min_split_mb=1,
            )
            win = MainWindow(d, cfg)
            win.show()

            def request(payload, token=None, method="POST"):
                c = http.client.HTTPConnection("127.0.0.1", win.effective_bridge_port, timeout=10)
                try:
                    c.request(
                        method,
                        "/api/add" if method == "POST" else "/api/status",
                        json.dumps(payload),
                        {"X-AriaPlus-Token": token or cfg["bridge_token"]},
                    )
                    resp = c.getresponse()
                    return resp.status, json.loads(resp.read())
                finally:
                    c.close()

            try:
                wait_for(lambda: not win.polling)
                self.assertIn("1.37.0", win.connection.text(), win.message.text())
                opts = win.worker.submit(win.service.engine.rpc, "aria2.getGlobalOption").result()
                self.assertEqual(opts["max-concurrent-downloads"], "2")
                self.assertEqual(opts["max-connection-per-server"], "3")
                self.assertEqual(opts["split"], "64")
                self.assertEqual(request({}, method="GET")[1]["version"], VERSION)
                self.assertEqual(request({}, token="invalid")[0], 401)
                self.assertEqual(request([])[0], 400)
                self.assertEqual(request({"url": "incorrect"})[0], 400)
                body = dict(
                    url=f"http://127.0.0.1:{srv.server_port}/slow_test.bin",
                    filename="example.bin",
                    cookie="synthetic_test=example",
                )
                status, data = request(body)
                self.assertEqual(status, 200, data)
                gid = data["gid"]
                self.assertTrue(gid)
                self.assertIn(gid, load_json(Path(d) / "meta.json"))
                self.assertEqual(request(body)[0], 400)
                wait_for(lambda: gid in win.items and win.rows[gid]["completed_cache"] > 0)
                win.tree.setCurrentItem(win.items[gid])
                win.tools["pause"].click()
                wait_for(lambda: win.rows[gid]["status_cache"] == "paused")
                win.switch("paused")
                self.assertEqual(win.count.text(), "1")
                win.search.setText("NO_MATCH")
                self.assertEqual(win.count.text(), "0")
                win.search.setText("EXAMPLE")
                self.assertEqual(win.count.text(), "1")
                win.tree.setCurrentItem(win.items[gid])
                win.resume_selected()
                wait_for(lambda: win.rows[gid]["status_cache"] == "active")
                self.assertNotIn("synthetic_test", (Path(d) / "meta.json").read_text())
                wins = []
                win.worker.submit(time.sleep, 0.5)
                QTimer.singleShot(40, lambda: wins.append(1))
                win.refresh()
                wait_for(lambda: bool(wins), 0.35)
                self.assertTrue(win.polling)
            finally:
                win.quit_app()
                wait_for(lambda: win.service.engine.proc is None and win.worker._shutdown)
                win.hide()
            session = Path(d) / "engine_data" / "aria2.session"
            self.assertNotIn("synthetic_test", session.read_text())
            self.assertFalse(session.with_suffix(".pending").exists())
            self.assertIn(gid, session.read_text())
            relaunched = Downloads(d, cfg)
            try:
                rows = relaunched.snapshot()[0]
                self.assertEqual(list(rows), [gid])
                relaunched.run_batch("remove", [(gid, False)])
                self.assertFalse(relaunched.snapshot()[0])
                self.assertTrue((Path(d) / "example.bin").exists())
            finally:
                relaunched.engine.stop(force=True)

    def test_list(self):
        with tempfile.TemporaryDirectory() as d:
            win = MainWindow(d, defaults(), online=False)
            win.show()
            app.processEvents()
            rows = {
                str(n): dict(
                    gid=str(n),
                    name=f"sample-{n}.zip",
                    status_cache="complete",
                    total_cache=n,
                    completed_cache=n,
                    urls=["https://example.org/file"],
                )
                for n in range(1000)
            }
            stat = dict(downloadSpeed="0", uploadSpeed="0", numActive="0")
            win.render(rows, stat, "1.37.0")
            app.processEvents()
            win.render(rows, stat, "1.37.0")
            self.assertEqual(win.count.text(), "1000")
            win.search.setText("sample-987.")
            self.assertEqual(win.count.text(), "1")
            win.search.clear()
            win.switch("active")
            self.assertEqual(win.count.text(), "0")
            win.hide()
            win.worker.shutdown()
