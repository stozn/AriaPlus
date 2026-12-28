"""Update state shared by settings dialogs. Never block the download worker."""

import time

from PySide6.QtCore import QObject, Qt, QThreadPool, QTimer, Signal, Slot

import app_update
import engine_update
import native
from options import VERSION


class AppUpdates(QObject):
    changed = Signal()
    finished = Signal(object, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.installed = native.installed()
        self.directory = parent.service.path
        self.available = self.ready = None
        self.busy = False
        self.message = (
            "确认后下载，安装前会保存任务并退出，更新完成后自动重启。"
            if self.installed
            else "下载新版便携包后，退出程序并解压到原目录，保留 data 文件夹。"
        )
        self.finished.connect(self._finish, Qt.QueuedConnection)
        if self.installed and parent.online:
            QTimer.singleShot(30000, self, lambda: app_update.clean_old_installers(self.directory))
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.automatic)
            self.timer.start(60 * 60 * 1000)
            QTimer.singleShot(12000, self, self.automatic)

    @Slot()
    def automatic(self):
        if self.parent()._quitting or self.available or not self.parent().settings["check_app_updates"]:
            return
        try:
            if 0 <= time.time() - (self.directory / "last-check").stat().st_mtime < 86400:
                return
        except OSError:
            pass
        self.run()

    @property
    def caption(self):
        if self.ready:
            return "退出并安装" if self.installed else "打开文件夹"
        if self.busy:
            return "正在下载…" if self.available else "正在检查…"
        return f"下载 {self.available.version}" if self.available else "检查软件更新"

    @Slot()
    def defer(self):
        if self.busy:
            return
        self.ready = self.available = None
        self.message = "已保留当前版本，可随时重新检查。"
        self.changed.emit()

    @Slot()
    def run(self):
        if self.busy or self.ready:
            return
        self.busy = True
        package = self.available
        self.message = "正在下载并校验更新包…" if package else "正在查询 AriaPlus 最新稳定版…"
        self.changed.emit()

        def work():
            try:
                if package:
                    result = app_update.prepare(self.directory, package)
                else:
                    result = app_update.check_latest(self.installed)
            except engine_update.UpdateError as exc:
                self.finished.emit(None, str(exc))
            except Exception:
                self.finished.emit(None, "更新失败，请检查网络和数据目录权限。")
            else:
                self.finished.emit(result, "")

        QThreadPool.globalInstance().start(work)

    @Slot(object, str)
    def _finish(self, result, error):
        self.busy = False
        if self.installed and not self.available:
            try:
                (self.directory / "last-check").touch()
            except OSError:
                pass
        if error:
            self.message = error
            self.available = None
        elif self.available:
            self.ready = result
            self.message = (
                f"AriaPlus {self.available.version} 已校验。安装时会暂停下载，完成后自动重启程序。"
                if self.installed
                else "便携包已校验。退出程序后，解压覆盖程序文件并保留 data 目录。"
            )
        elif result:
            self.available = result
            self.message = (
                f"发现新版 AriaPlus {result.version}（{result.size / 1048576:.1f} MB），确认后下载。"
            )
        else:
            self.message = f"当前已是最新稳定版（AriaPlus {VERSION}）。"
        self.changed.emit()


class EngineUpdates(QObject):
    changed = Signal()
    finished = Signal(object, str)

    def __init__(self, engine, parent):
        super().__init__(parent)
        self.engine = engine
        self.current = engine.version or engine_update.BUNDLED_VERSION
        self.available = None
        self.ready = False
        self.busy = False
        self.message = "手动检查 aria2 官方稳定版。确认更新后下载，下次启动 AriaPlus 时生效。"
        self.warning = ""
        self.finished.connect(self._finish, Qt.QueuedConnection)

    def engine_ready(self):
        if self.engine.version and self.engine.version != self.current:
            self.current = self.engine.version
            self.changed.emit()
        if self.engine.update_warning and not self.warning:
            self.warning = self.engine.update_warning
            self.message = self.warning
            self.parent().notice(self.warning, True)
            self.changed.emit()

    @property
    def caption(self):
        if self.ready:
            return "等待重启"
        if self.busy:
            return "正在更新…" if self.available else "正在检查…"
        return f"更新到 {self.available.version}" if self.available else "检查引擎更新"

    @Slot()
    def defer(self):
        if self.available and not self.busy:
            self.available = None
            self.message = "已保留当前引擎，随时可以重新检查更新。"
            self.changed.emit()

    @Slot()
    def run(self):
        if self.busy or self.ready:
            return
        self.busy = True
        release = self.available
        current = self.current
        directory = self.engine.data_dir
        self.message = "正在下载并校验更新包，当前下载不受影响。" if release else "正在查询 aria2 官方发布页…"
        self.changed.emit()

        def work():
            try:
                if release:
                    engine_update.prepare(directory, release)
                    result = None
                else:
                    result = engine_update.check_latest(current)
            except engine_update.UpdateError as exc:
                self.finished.emit(None, str(exc))
            except Exception:
                self.finished.emit(None, "更新失败，已保留原引擎。请检查网络、磁盘空间和目录权限后重试。")
            else:
                self.finished.emit(result, "")

        QThreadPool.globalInstance().start(work)

    @Slot(object, str)
    def _finish(self, result, error):
        self.busy = False
        if error:
            self.message = error
            self.available = None
        elif self.available:
            self.message = (
                f"aria2 {self.available.version} 已就绪。请在下载结束后从托盘退出并重新启动 AriaPlus。"
            )
            self.available = None
            self.ready = True
        elif result and engine_update.version_key(result.version) > engine_update.version_key(self.current):
            self.available = result
            self.message = f"发现新版 aria2 {result.version}（{result.size / 1048576:.1f} MB）。确认后下载并校验，重启后生效。"
        else:
            self.message = f"当前已是最新稳定版（aria2 {self.current}）。"
        self.changed.emit()
