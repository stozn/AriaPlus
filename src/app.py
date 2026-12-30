"""AriaPlus desktop client. Qt owns the view, the worker owns aria2 and disk state."""

import hashlib
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QLockFile, QSize, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSystemTrayIcon,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

import app_update
import native
from bridge import start_bridge
from dialogs import AddTaskDialog, DetailDialog, ReplaceUrlDialog, SettingsDialog
from native import SESSION, data_path, register, unregister
from options import VERSION, clean_urls, normalize
from service import Downloads, load_json, readable_size, save_json
from update_panel import AppUpdates, EngineUpdates
from widgets import STATUS_TEXT, STYLE, TaskDelegate, TaskItem, TransferGraph, empty_art, icon, source_text

FILTERS = {
    "all": ("全部任务", set()),
    "active": ("下载中", {"active", "waiting"}),
    "paused": ("已暂停", {"paused", "stopped", "notlive"}),
    "complete": ("已完成", {"complete"}),
    "error": ("下载失败", {"error", "removed"}),
}


def label(text, role=""):
    w = QLabel(text)
    w.setObjectName(role)
    w.setTextFormat(Qt.PlainText)
    return w


def button(name, text, action, role=""):
    w = QPushButton(text)
    w.setObjectName(role)
    w.setIcon(icon(name, "#ffffff" if role == "new" else "#50617b"))
    w.setIconSize(QSize(18, 18))
    w.setCursor(Qt.PointingHandCursor)
    w.clicked.connect(lambda: action())
    return w


def eta(seconds):
    if seconds == float("inf"):
        return "—"
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return (f"{h}:" if h else "") + f"{m:02d}:{s:02d}"


class MainWindow(QMainWindow):
    finished = Signal(object, object)

    def __init__(self, data_dir, settings, *, online=True):
        super().__init__()
        self.settings = settings
        self.service = Downloads(data_dir, settings)
        self.engine_updates = EngineUpdates(self.service.engine, self)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aria")
        self.finished.connect(self._deliver, Qt.QueuedConnection)
        self._quitting = self.polling = self.busy = self.refresh_again = False
        self.bridge_srv = None
        self.browser_status = "浏览器连接未启用"
        self.mode = "all"
        self.items, self.rows = {}, {}
        self.pending_select = None
        self.online = online
        self.install_on_exit = None
        self.app_updates = AppUpdates(self)
        self.setWindowTitle("AriaPlus")
        self.setWindowIcon(icon("brand"))
        self.setMinimumSize(900, 560)
        self.resize(1170, 730)
        self.setAcceptDrops(True)
        self._build()
        self.app_updates.changed.connect(self._update_badge)
        self._tray()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self._selection()
        if online:
            self._bridge()
            self.refresh()

    def _bridge(self):
        try:
            self.bridge_srv = start_bridge(lambda: self.service.summary, self._browser_add)
        except OSError as exc:
            self.notice(f"浏览器连接未启动 · {exc}", True)

    def configure_browser(self, *, packaged):
        directory = self.service.path
        if not self.bridge_srv:
            self.browser_status = "本机连接服务启动失败"
            return
        try:
            if self.settings["browser_enabled"]:
                save_json(
                    directory / SESSION,
                    {
                        "pid": os.getpid(),
                        "port": self.bridge_srv.server_port,
                        "secret": self.bridge_srv.bridge_token,
                    },
                )
                if packaged:
                    register(directory)
                self.browser_status = "已启用自动连接" if packaged else "请使用 Windows 发布版自动连接"
            else:
                (directory / SESSION).unlink(missing_ok=True)
                if packaged:
                    unregister(directory)
                self.browser_status = "浏览器连接已关闭"
        except OSError as exc:
            self.browser_status = "浏览器连接设置失败"
            self.notice(f"{self.browser_status} · {exc}", True)
        self.connection.setToolTip(self.browser_status)

    def _browser_add(self, spec):
        if self._quitting:
            raise RuntimeError("正在退出")
        return self.dispatch(self.service.add, self._added, spec, True)

    def _added(self, future):
        if not future.cancelled() and not future.exception():
            self.pending_select = future.result()
            self.refresh()

    def dispatch(self, job, after, *args):
        future = self.worker.submit(job, *args)
        future.add_done_callback(lambda done: self.finished.emit(after, done))
        return future

    @Slot(object, object)
    def _deliver(self, callback, future):
        if not self._quitting or callback == self._stopped:
            callback(future)

    def _build(self):
        self.setStyleSheet(STYLE)
        body = QWidget()
        body.setObjectName("body")
        self.setCentralWidget(body)
        layout = QHBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(214)
        left = QVBoxLayout(rail)
        left.setContentsMargins(15, 24, 15, 15)
        left.setSpacing(5)
        brand = QHBoxLayout()
        brand.setContentsMargins(8, 0, 0, 0)
        mark = QLabel()
        mark.setPixmap(icon("brand").pixmap(36, 36))
        brand.addWidget(mark)
        brand.addSpacing(6)
        brand.addWidget(label("AriaPlus", "brand"))
        brand.addStretch()
        left.addLayout(brand)
        left.addSpacing(19)
        left.addWidget(label("   任务管理", "section"))
        left.addSpacing(3)
        self.nav = {}
        for key, (title, _) in FILTERS.items():
            b = button(key, "  " + title, lambda k=key: self.switch(k), "nav")
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setFixedHeight(42)
            counter = label("0", "counter")
            counter.setAlignment(Qt.AlignCenter)
            counter.setFixedHeight(22)
            counter.setAttribute(Qt.WA_TransparentForMouseEvents)
            line = QHBoxLayout(b)
            line.setContentsMargins(0, 0, 15, 0)
            line.addStretch()
            line.addWidget(counter)
            left.addWidget(b)
            self.nav[key] = b, counter
        left.addStretch()
        meter = QFrame()
        meter.setObjectName("meter")
        stats = QVBoxLayout(meter)
        stats.setContentsMargins(14, 12, 14, 12)
        stats.setSpacing(4)
        stats.addWidget(label("实时下载速度", "section"))
        self.speed = label("0 B/s", "big")
        stats.addWidget(self.speed)
        self.graph = TransferGraph()
        stats.addWidget(self.graph)
        self.upload = label("上传    0 B/s", "section")
        stats.addWidget(self.upload)
        left.addWidget(meter)
        left.addSpacing(5)
        self.settings_button = button("settings", "  设置", self.open_settings, "settings")
        self.settings_button.setIcon(icon("settings", "#c3cfe5"))
        self.settings_button.setToolTip("设置   Ctrl+,")
        left.addWidget(self.settings_button)
        layout.addWidget(rail)
        right = QVBoxLayout()
        right.setContentsMargins(26, 24, 26, 15)
        right.setSpacing(0)
        layout.addLayout(right, 1)
        head = QHBoxLayout()
        self.title = label("全部任务", "title")
        self.count = label("0", "count")
        head.addWidget(self.title)
        head.addSpacing(10)
        head.addWidget(self.count, 0, Qt.AlignVCenter)
        head.addStretch()
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("搜索文件名或来源")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("search", "#7888a3"), QLineEdit.LeadingPosition)
        self.search.setFixedSize(226, 40)
        self.search.textChanged.connect(self.apply_filter)
        head.addWidget(self.search)
        head.addSpacing(12)
        self.new_button = button("plus", " 新建任务", self.open_new_task, "new")
        self.new_button.setFixedHeight(40)
        self.new_button.setToolTip("新建任务   Ctrl+N")
        head.addWidget(self.new_button)
        right.addLayout(head)
        right.addSpacing(21)
        self.message = label("")
        self.message.setWordWrap(True)
        self.message.hide()
        right.addWidget(self.message)
        self.hide_notice = QTimer(self)
        self.hide_notice.setSingleShot(True)
        self.hide_notice.timeout.connect(self.message.hide)
        panel = QFrame()
        panel.setObjectName("panel")
        right.addWidget(panel, 1)
        content = QVBoxLayout(panel)
        content.setContentsMargins(1, 10, 1, 12)
        content.setSpacing(0)
        self.toolbar = QWidget()
        content.addWidget(self.toolbar)
        toolbar = QHBoxLayout(self.toolbar)
        toolbar.setContentsMargins(12, 1, 12, 10)
        toolbar.setSpacing(8)
        self.tools = {}
        for key, title, action in (
            ("pause", "暂停", self.pause_selected),
            ("resume", "继续", self.resume_selected),
            ("replace", "换链续传", self.open_replace_dialog),
            ("folder", "打开目录", self.open_selected_dir),
            ("remove", "移除", self.remove_selected),
        ):
            b = button(key, " " + title, action, "tool")
            b.setFixedHeight(35)
            self.tools[key] = b
            toolbar.addWidget(b)
        self.tools["remove"].setToolTip("仅移除记录，保留文件")
        self.tools["replace"].setToolTip("更换链接并继续下载   Ctrl+U")
        toolbar.addStretch()
        self.tree = tree = QTreeWidget()
        tree.setHeaderLabels([" 文件名", "状态", "进度", "大小", "速度", "剩余时间"])
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        tree.setItemDelegate(TaskDelegate(tree))
        tree.setMouseTracking(True)
        tree.setContextMenuPolicy(Qt.CustomContextMenu)
        tree.customContextMenuRequested.connect(self.context_menu)
        tree.itemDoubleClicked.connect(self.double_click)
        tree.itemSelectionChanged.connect(self._selection)
        header = tree.header()
        header.setMinimumSectionSize(75)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setStretchLastSection(False)
        for i, w in enumerate([280, 106, 175, 96, 109, 90]):
            tree.setColumnWidth(i, w)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        tree.sortByColumn(-1, Qt.AscendingOrder)
        tree.setSortingEnabled(True)
        content.addWidget(tree, 1)
        self.empty = QWidget(tree.viewport())
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setSpacing(9)
        empty_layout.addStretch()
        empty_mark = QLabel()
        empty_mark.setPixmap(empty_art())
        self.empty_title = label("暂无下载任务", "empty")
        self.empty_hint = label("拖入下载链接，或按 Ctrl+N 新建任务", "muted")
        for el in (empty_mark, self.empty_title, self.empty_hint):
            empty_layout.addWidget(el, 0, Qt.AlignHCenter)
        empty_layout.addStretch()
        self.empty.setLayout(empty_layout)
        tree.viewport().installEventFilter(self)
        right.addSpacing(13)
        footer = QHBoxLayout()
        self.detail = label("", "muted")
        self.detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.connection = label("正在连接下载引擎", "muted")
        footer.addWidget(self.detail, 1)
        footer.addWidget(self.connection)
        right.addLayout(footer)
        self.switch("all")
        for shortcut, action in (
            ("Ctrl+N", self.open_new_task),
            ("Ctrl+U", self.open_replace_dialog),
            ("Ctrl+F", self.search.setFocus),
            ("Delete", self.remove_selected),
            ("Ctrl+,", self.open_settings),
        ):
            act = QAction(self)
            act.setShortcut(shortcut)
            act.triggered.connect(lambda checked=False, fn=action: fn())
            self.addAction(act)

    def eventFilter(self, obj, event):
        if event.type() == event.Type.Resize and obj == self.tree.viewport():
            self.empty.setGeometry(obj.rect())
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "tree"):
            self.graph.setFixedHeight(24 if self.height() < 620 else 50)
            self.tree.setColumnHidden(5, self.width() < 1060)
            self.tree.setColumnWidth(2, 135 if self.width() < 1030 else 175)

    def _tray(self):
        self.tray = QSystemTrayIcon(icon("brand"), self)
        self.tray_menu = QMenu(self)
        self.tray_menu.addAction("显示 AriaPlus", self.show_from_tray)
        self.tray_menu.addAction("新建任务", self.open_new_task)
        self.tray_menu.addAction("退出", self.quit_app)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_activated)
        if self.online and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_from_tray()

    def show_from_tray(self):
        if self._quitting:
            return
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        target = QApplication.activeModalWidget() or self
        target.raise_()
        target.activateWindow()
        QApplication.alert(target, 1500)

    def notice(self, text, error=False):
        self.message.setStyleSheet(
            "padding:8px; margin-bottom:10px; border-radius:6px;"
            + ("background:#fff1e6; color:#95420e;" if error else "background:#ebf3ff; color:#2153c5;")
        )
        self.message.setText(text)
        self.message.show()
        self.hide_notice.start(10000 if error else 4000)

    def refresh(self):
        if self.polling:
            self.refresh_again = True
            return
        if self._quitting or not self.online:
            return
        self.polling = True
        self.dispatch(self.service.snapshot, self._snapshot_ready)

    def _snapshot_ready(self, future):
        self.polling = False
        try:
            rows, stat, version = future.result()
        except Exception as exc:
            self.connection.setText("●  下载引擎连接异常")
            self.connection.setStyleSheet("color:#b6442a")
            self.notice(f"刷新失败，将自动重试 · {exc}", True)
            self.timer.start(4000)
            return
        self.render(rows, stat, version)
        self.engine_updates.engine_ready()
        delay = 750 if int(stat["numActive"]) and self.isVisible() else 2200
        self.timer.start(0 if self.refresh_again else delay)
        self.refresh_again = False

    def render(self, rows, stat, version):
        self.tree.setUpdatesEnabled(False)
        try:
            for gid in self.items.keys() - rows.keys():
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(self.items.pop(gid)))
            for gid, m in reversed(rows.items()):
                if m == self.rows.get(gid):
                    continue
                self._update_row(gid, m)
            self.rows = rows
            self.apply_filter()
            if self.pending_select and self.pending_select in self.items:
                selected = self.items[self.pending_select]
                if not selected.isHidden():
                    self.tree.setCurrentItem(selected)
                    self.tree.scrollToItem(selected)
                self.pending_select = None
        finally:
            self.tree.setUpdatesEnabled(True)
        speed = int(stat["downloadSpeed"])
        self.speed.setText(readable_size(speed) + "/s")
        self.upload.setText("上传    " + readable_size(stat["uploadSpeed"]) + "/s")
        self.graph.push(speed)
        self.connection.setText("●  aria2  " + version + "   已连接")
        self.connection.setStyleSheet("color:#008267")
        self.tray.setToolTip(f"AriaPlus   {stat['numActive']} 个任务下载中   {readable_size(speed)}/s")

    def _update_row(self, gid, m):
        item = self.items.get(gid)
        fresh = item is None
        if fresh:
            item = TaskItem()
            item.setData(0, Qt.UserRole, gid)
        name = m.get("name") or gid
        st = m.get("status_cache", "notlive")
        done, total, speed = (int(m.get(k) or 0) for k in ("completed_cache", "total_cache", "speed"))
        pct = 100 if st == "complete" else min(100, done * 100 / total) if total else 0
        seconds = max(0, total - done) / speed if speed and total and st == "active" else float("inf")
        item.keys = (name.casefold(), st, pct, total, speed, seconds)
        values = (
            name,
            STATUS_TEXT.get(st, st),
            f"{pct:.1f}%" if 0 < pct < 100 else f"{pct:.0f}%",
            readable_size(total) if total else "—",
            readable_size(speed) + "/s" if speed else "—",
            eta(seconds),
        )
        for col, value in enumerate(values):
            item.setText(col, value)
            item.setData(col, Qt.UserRole + 1, st)
        item.setData(0, Qt.UserRole + 2, source_text(m))
        item.setData(2, Qt.UserRole + 2, pct)
        item.setToolTip(0, m.get("path") or name)
        item.setToolTip(1, m.get("error") or STATUS_TEXT.get(st, st))
        item.setToolTip(2, readable_size(done) + " / " + readable_size(total))
        if fresh:
            self.tree.insertTopLevelItem(0, item)
            self.items[gid] = item

    def switch(self, key):
        self.mode = key
        self.title.setText(FILTERS[key][0])
        for k, (b, counter) in self.nav.items():
            b.setChecked(k == key)
            counter.setStyleSheet("color:white; background:#5883ff;" if k == key else "")
            b.setIcon(icon(k, "#ffffff" if k == key else "#afc0dd"))
        self.apply_filter()

    def apply_filter(self):
        query = self.search.text().strip().casefold()
        visible = 0
        counts = {key: 0 for key in FILTERS}
        for gid, m in self.rows.items():
            item = self.items[gid]
            status = m.get("status_cache")
            for k, (_, states) in FILTERS.items():
                if not states or status in states:
                    counts[k] += 1
            states = FILTERS[self.mode][1]
            show = not states or status in states
            if query and show:
                show = query in " ".join([m.get("name") or "", *m.get("urls", [])]).casefold()
            if not show and item.isSelected():
                item.setSelected(False)
            if item.isHidden() == show:
                item.setHidden(not show)
            visible += show
        for k, n in counts.items():
            self.nav[k][1].setText(str(n))
        self.count.setText(str(visible))
        self.toolbar.setVisible(bool(visible))
        self.tree.setHeaderHidden(not visible)
        self.empty.setVisible(not visible)
        if not visible:
            self.empty_title.setText(
                "未找到匹配的任务" if query else ("暂无下载任务" if self.mode == "all" else "此分类暂无任务")
            )
            self.empty_hint.setText("试试文件名或来源域名" if query else "拖入下载链接，或按 Ctrl+N 新建任务")
        self._selection()

    def selected(self):
        return [
            i.data(0, Qt.UserRole)
            for i in self.tree.selectedItems()
            if not i.isHidden() and i.data(0, Qt.UserRole) in self.rows
        ]

    def _selection(self):
        gids = self.selected()
        statuses = {self.rows[g].get("status_cache") for g in gids}
        for name, enabled in (
            ("pause", statuses & FILTERS["active"][1]),
            ("resume", statuses & (FILTERS["paused"][1] | FILTERS["error"][1])),
            ("replace", gids and "complete" not in statuses),
            ("remove", gids),
            ("folder", len(gids) == 1),
        ):
            self.tools[name].setEnabled(bool(enabled) and not self.busy)
        self.new_button.setEnabled(not self.busy)
        self.settings_button.setEnabled(not self.busy)
        if len(gids) == 1:
            m = self.rows[gids[0]]
            text = f"已下载 {readable_size(m.get('completed_cache'))}    ·    {m.get('path') or m.get('dir', '')}"
        elif gids:
            text = f"已选中 {len(gids)} 个任务"
        else:
            text = "Ctrl+N  新建任务      Ctrl+F  搜索      Ctrl+U  换链续传"
        self.detail.setToolTip(text)
        self.detail.setText(self.detail.fontMetrics().elidedText(text, Qt.ElideMiddle, self.detail.width()))

    def batch(self, action, jobs):
        if self.busy or not jobs:
            return
        self.busy = True
        self._selection()
        self.notice("正在校验换链请求…" if action == "replace" else "正在处理任务…")

        def done(future):
            self.busy = False
            self._selection()
            try:
                result, errors = future.result()
                if result and action in ("add", "replace", "resume"):
                    self.pending_select = result[-1]
                    self.switch("all")
                    self.search.clear()
                if errors and action == "replace":
                    title = "未更换链接" if not result else f"已更换 {len(result)} 个，失败 {len(errors)} 个"
                    warning = QMessageBox(QMessageBox.Warning, title, "", QMessageBox.Ok, self)
                    warning.setTextFormat(Qt.PlainText)
                    warning.setText("\n\n".join(errors[:3]))
                    if len(errors) > 3:
                        warning.setDetailedText("\n\n".join(errors))
                    warning.exec()
                elif errors:
                    self.notice(f"成功 {len(result)} 个，失败 {len(errors)} 个 · {errors[0]}", True)
                else:
                    self.notice(
                        {
                            "add": "已创建",
                            "replace": "已提交换链",
                            "pause": "已暂停",
                            "resume": "已继续",
                            "remove": "已移除",
                        }[action]
                        + f" {len(result)} 个任务"
                    )
            except Exception as exc:
                self.notice(f"操作失败 · {exc}", True)
            self.refresh()

        self.dispatch(self.service.run_batch, done, action, jobs)

    def open_new_task(self, text=None):
        if self.busy:
            return
        dlg = AddTaskDialog(self, self.settings)
        if isinstance(text, str):
            dlg.url_edit.setPlainText(text)
        while dlg.exec() == QDialog.Accepted:
            try:
                urls = clean_urls(dlg.get_urls())
                directory = dlg.dir_edit.text().strip() or self.settings["default_dir"]
                mirror = dlg.mirror_cb.isChecked()
                params = dict(
                    dir=directory,
                    auto_connections=dlg.auto_cb.isChecked(),
                    split=None if dlg.auto_cb.isChecked() else dlg.split_combo.value(),
                    proxy=dlg.proxy_edit.text().strip(),
                    user_agent=dlg.ua_edit.text().strip(),
                    referer=dlg.referer_edit.text().strip(),
                    cookie=dlg.cookie_edit.text().strip(),
                )
                if mirror or len(urls) == 1:
                    params["filename"] = dlg.name_edit.text().strip()
                groups = [urls] if mirror else [[u] for u in urls]
                if self.settings["default_dir"] != directory:
                    self.save_settings(dict(self.settings, default_dir=directory))
                self.batch("add", [(dict(params, urls=group),) for group in groups])
                return
            except ValueError as exc:
                QMessageBox.warning(self, "无法添加", str(exc))

    def dragEnterEvent(self, event):
        if event.mimeData().hasText() and not self.busy:
            event.acceptProposedAction()

    def dropEvent(self, event):
        text = event.mimeData().text().strip()
        if text:
            event.acceptProposedAction()
            self.open_new_task(text)

    def pause_selected(self):
        self.batch(
            "pause", [(g,) for g in self.selected() if self.rows[g]["status_cache"] in FILTERS["active"][1]]
        )

    def resume_selected(self):
        self.batch(
            "resume",
            [
                (g,)
                for g in self.selected()
                if self.rows[g]["status_cache"] in (FILTERS["paused"][1] | FILTERS["error"][1])
            ],
        )

    def open_replace_dialog(self):
        gids = self.selected()
        if not gids or not self.tools["replace"].isEnabled():
            return
        if len(gids) > 1:
            gids.sort(key=lambda g: self.tree.indexOfTopLevelItem(self.items[g]))
            text, ok = QInputDialog.getMultiLineText(
                self, "批量更换链接", f"按列表顺序输入 {len(gids)} 行链接，或输入一个共用镜像"
            )
            if not ok:
                return
            lines = [s.strip() for s in text.splitlines() if s.strip()]
            if len(lines) not in (1, len(gids)):
                self.notice("链接数量与选中的任务数不匹配", True)
                return
            jobs = [
                (g, dict(new_urls=[lines[0] if len(lines) == 1 else lines[i]])) for i, g in enumerate(gids)
            ]
        else:
            g = gids[0]
            m = self.rows[g]
            dlg = ReplaceUrlDialog(
                self,
                dict(
                    name=m.get("name", g),
                    dir=m.get("dir", ""),
                    status=m["status_cache"],
                    completedLength=m.get("completed_cache"),
                    totalLength=m.get("total_cache"),
                    old_urls=m.get("urls", []),
                ),
            )
            if dlg.exec() != QDialog.Accepted:
                return
            jobs = [(g, dlg.get_params())]
        try:
            for _, spec in jobs:
                clean_urls(spec["new_urls"])
        except ValueError as exc:
            self.notice(str(exc), True)
            return
        self.batch("replace", jobs)

    def remove_selected(self, delete_files=False):
        gids = self.selected()
        if self.busy or not gids or self.search.hasFocus():
            return
        if (
            delete_files
            and QMessageBox.question(
                self,
                "永久删除",
                f"确认删除 {len(gids)} 个任务、已下载文件及断点记录？此操作无法撤销。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        self.batch("remove", [(g, delete_files) for g in gids])

    def open_selected_dir(self):
        gids = self.selected()
        if not gids:
            return
        m = self.rows[gids[0]]
        path = m.get("path")
        if path and os.path.isfile(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(m.get("dir") or self.settings["default_dir"])):
            self.notice("无法打开下载目录", True)

    def _update_badge(self):
        package = self.app_updates.available
        self.settings_button.setText(f"  设置    ·    新版 {package.version}" if package else "  设置")

    def open_settings(self):
        if self.busy:
            return
        dlg = SettingsDialog(self, self.settings)
        if dlg.exec() == QDialog.Accepted:
            self.save_settings(normalize(dlg.result_settings()))
        dlg.deleteLater()

    def save_settings(self, settings):
        def done(future):
            if future.exception():
                self.notice(f"设置保存失败 · {future.exception()}", True)
                return
            self.settings = settings
            self.notice("设置已保存")
            self.configure_browser(packaged=bool(getattr(sys, "frozen", False)))
            self.refresh()

        self.dispatch(self.service.configure, done, settings)

    def show_details(self):
        gids = self.selected()
        if not gids:
            return
        m = self.rows[gids[0]]
        st = dict(
            gid=m["gid"],
            files=[{"path": m.get("path") or m.get("name")}],
            dir=m.get("dir", ""),
            status=m["status_cache"],
            completedLength=m.get("completed_cache"),
            totalLength=m.get("total_cache"),
            errorMessage=m.get("error", ""),
        )
        DetailDialog(self, st, m.get("urls", [])).exec()

    def copy_urls(self):
        urls = [url for g in self.selected() for url in self.rows[g].get("urls", [])]
        if urls:
            QApplication.clipboard().setText("\n".join(urls))
            self.notice(f"已复制 {len(urls)} 条下载链接")

    def context_menu(self, pos):
        menu = QMenu(self)
        if self.selected():
            for key in ("resume", "pause", "replace", "folder"):
                b = self.tools[key]
                a = menu.addAction(b.icon(), b.text().strip(), b.click)
                a.setEnabled(b.isEnabled())
            menu.addSeparator()
            menu.addAction("查看详情", self.show_details)
            menu.addAction("复制下载链接", self.copy_urls)
            menu.addSeparator()
            menu.addAction("从列表移除，保留文件", lambda: self.remove_selected())
            menu.addAction("删除任务和文件…", lambda: self.remove_selected(True))
        else:
            menu.addAction("新建任务", self.open_new_task)
        menu.exec(self.tree.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def double_click(self, item, column):
        status = item.data(0, Qt.UserRole + 1)
        if status == "complete":
            self.open_selected_dir()
        elif status in ("error", "notlive"):
            self.open_replace_dialog()
        elif status == "paused":
            self.resume_selected()
        else:
            self.show_details()

    def closeEvent(self, event):
        if self._quitting and self._shutdown_done:
            event.accept()
            return
        event.ignore()
        if self.settings.get("close_to_tray") and self.tray.isVisible() and not self._quitting:
            self.hide()
            self.tray.showMessage(
                "AriaPlus", "下载会在后台继续。右键托盘图标可退出。", QSystemTrayIcon.Information, 2500
            )
        else:
            self.quit_app()

    def quit_app(self):
        if self._quitting:
            return
        self._quitting = self.service.closing = True
        self._shutdown_done = False
        self.timer.stop()
        self.tray.hide()
        self.setEnabled(False)
        self.notice("正在保存下载进度…")

        def stop():
            try:
                if self.bridge_srv:
                    self.bridge_srv.shutdown()
                    self.bridge_srv.server_close()
            finally:
                self.service.stop()

        self.dispatch(stop, self._stopped)

    def _stopped(self, future):
        self.worker.shutdown(wait=False)
        self._shutdown_done = True
        if future.exception():
            self.install_on_exit = None
            QMessageBox.warning(self, "退出时保存失败", str(future.exception()))
        QApplication.instance().quit()


def activation_name(directory):
    canonical = os.path.normcase(str(Path(directory).resolve()))
    return "AriaPlus-" + hashlib.sha256(canonical.encode()).hexdigest()[:32]


class ActivationServer(QLocalServer):
    """Wake the lock owner even on Windows installations that deny named pipes."""

    def __init__(self, directory, window):
        super().__init__(window)
        self.window = window
        self.marker = None
        self.setSocketOptions(QLocalServer.UserAccessOption)
        self.newConnection.connect(self._activate)
        if self.listen(activation_name(directory)):
            return

        # The lock owner is the only writer of the configuration. A timestamp
        # change on a per-process marker carries no command or user data.
        self.watcher = QFileSystemWatcher(self)
        marker = directory / f"desktop.{os.getpid()}.wake"
        try:
            marker.touch()
            if self.watcher.addPath(str(marker)):
                self.marker = marker
                self.watcher.fileChanged.connect(window.show_from_tray)
                return
        except OSError:
            pass
        window.notice("无法启用重复启动唤醒。请点击托盘图标恢复窗口。", True)

    def _activate(self):
        while self.hasPendingConnections():
            client = self.nextPendingConnection()
            client.disconnectFromServer()
            client.deleteLater()
        self.window.show_from_tray()

    def close(self):
        if self.marker:
            self.watcher.removePath(str(self.marker))
            try:
                self.marker.unlink(missing_ok=True)
            except OSError:
                pass
            self.marker = None
        super().close()


def activate_existing(directory, lock):
    owner = lock.getLockInfo()
    pid = owner[0] if owner else 0
    if sys.platform == "win32" and pid > 0:
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(pid)
    # The owner may still be constructing its window.
    deadline = time.monotonic() + 1.5
    name = activation_name(directory)
    while time.monotonic() < deadline:
        socket = QLocalSocket()
        socket.connectToServer(name)
        if socket.waitForConnected(150):
            socket.disconnectFromServer()
            return True
        socket.abort()
        if pid > 0:
            try:
                marker = directory / f"desktop.{pid}.wake"
                if not marker.is_symlink():
                    os.utime(marker)
                    return True
            except OSError:
                pass
        time.sleep(0.06)
    return False


def run_desktop(app, directory, *, check_only=False):
    """Keep the data lock alive for the entire Qt event loop, including smoke tests."""
    lock = QLockFile(str(directory / "desktop.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if check_only:
            return 1
        if lock.error() != QLockFile.LockFailedError:
            raise OSError(f"无法锁定数据目录，请检查写入权限 · {directory}")
        if activate_existing(directory, lock):
            return 0
        if not lock.tryLock(0):
            QMessageBox.warning(None, "AriaPlus", "未能唤醒现有窗口。若旧版仍在运行，请先从托盘退出旧版。")
            return 1
    server = None
    try:
        settings = normalize(load_json(directory / "config.json"))
        if check_only:
            settings.update(default_dir=str(directory))
        save_json(directory / "config.json", settings)
        window = MainWindow(directory, settings)
        server = ActivationServer(directory, window)
        if check_only or "--tray" not in sys.argv or not window.tray.isVisible():
            window.show()
        if not check_only:
            window.configure_browser(packaged=bool(getattr(sys, "frozen", False)))
            result = app.exec()
            if window.install_on_exit and window._shutdown_done:
                try:
                    app_update.launch(directory, window.install_on_exit)
                except (OSError, app_update.UpdateError) as exc:
                    QMessageBox.warning(None, "无法安装更新", f"{exc}\n请重新启动 AriaPlus 后再试。")
                    return 1
            return result

        # No user files or external downloads. Exercise the real startup and shutdown paths.
        ok = False

        def check():
            nonlocal ok
            if window._quitting:
                return
            if window.polling:
                QTimer.singleShot(100, check)
                return
            ok = bool(
                lock.isLocked()
                and window.service.engine.version
                and window.bridge_srv
                and window.isVisible()
                and not window.grab().isNull()
                and not window.message.text()
            )
            window.quit_app()

        QTimer.singleShot(100, check)
        QTimer.singleShot(18000, window.quit_app)
        app.exec()
        return 0 if ok and window._shutdown_done and window.service.engine.proc is None else 1
    finally:
        if server:
            server.close()
        try:
            (directory / SESSION).unlink(missing_ok=True)
        except OSError:
            pass
        lock.unlock()


def main():
    check_only = "--smoke-test" in sys.argv
    if check_only:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication(sys.argv)
    app.setApplicationName("AriaPlus")
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setWindowIcon(icon("brand"))
    if check_only:
        with tempfile.TemporaryDirectory(prefix="ariaplus_smoke_") as folder:
            return run_desktop(app, Path(folder), check_only=True)
    try:
        if native.installed():
            import ctypes

            from migration import first_launch

            # Held by Windows until process exit. Setup and uninstall both check this mutex.
            create_mutex = ctypes.windll.kernel32.CreateMutexW
            create_mutex.restype = ctypes.c_void_p
            if not create_mutex(None, False, "AriaPlus.Installed.Desktop"):
                raise ctypes.WinError()
            if not first_launch():
                return 0
        return run_desktop(app, data_path())
    except Exception as exc:
        QMessageBox.critical(None, "无法启动 AriaPlus", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
