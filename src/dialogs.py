"""Task editors use copies of the settings and the latest published task snapshot."""

import os
from html import escape

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIntValidator, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from options import DEFAULT_UA, VERSION
from service import readable_size as format_size
from widgets import STATUS_TEXT, icon


def editor_layout(dialog, title, symbol):
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 20, 24, 22)
    layout.setSpacing(15)
    head = QHBoxLayout()
    mark = QLabel()
    mark.setPixmap(icon(symbol, "#305fea").pixmap(23, 23))
    head.addWidget(mark)
    head.addSpacing(4)
    heading = QLabel(title)
    heading.setObjectName("dialogTitle")
    head.addWidget(heading)
    head.addStretch()
    layout.addLayout(head)
    return layout


def make_form(parent=None):
    form = QFormLayout(parent)
    form.setVerticalSpacing(12)
    form.setHorizontalSpacing(16)
    form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    form.setContentsMargins(0, 0, 0, 0)
    return form


def control_row(*widgets):
    row = QHBoxLayout()
    row.setSpacing(8)
    for widget in widgets:
        row.addWidget(widget)
    return row


def inline_unit(editor, unit):
    """Keep the unit visible without including it in editable or copied text."""
    label = QLabel(unit, editor)
    label.setObjectName("unit")
    label.setAttribute(Qt.WA_TransparentForMouseEvents)
    layout = QHBoxLayout(editor)
    layout.setContentsMargins(0, 0, 2, 0)
    layout.addWidget(label, 0, Qt.AlignRight | Qt.AlignVCenter)
    editor.setTextMargins(0, 0, label.sizeHint().width() + 12, 0)
    return label


def steps(field, *extras):
    field.setButtonSymbols(QSpinBox.NoButtons)
    minus = QPushButton("−")
    plus = QPushButton("+")
    for btn, title, change in ((minus, "减少", field.stepDown), (plus, "增加", field.stepUp)):
        btn.setObjectName("step")
        btn.setToolTip(title)
        btn.setAccessibleName(title)
        btn.setAutoDefault(False)
        btn.setAutoRepeat(True)
        btn.setFixedSize(36, 36)
        btn.clicked.connect(change)

    def update(value):
        minus.setEnabled(value > field.minimum())
        plus.setEnabled(value < field.maximum())

    field.valueChanged.connect(update)
    update(field.value())
    return control_row(field, minus, plus, *extras)


class NumberChoice(QComboBox):
    """Offer presets without restricting the user to the listed values."""

    def __init__(self, current, presets, auto):
        super().__init__()
        self.previous = int(current)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setCompleter(None)
        self.lineEdit().setMaxLength(4)
        self.addItems([str(n) for n in presets])
        self.lineEdit().setValidator(QIntValidator(1, presets[-1], self))
        self.setEditText(str(current))
        self.lineEdit().editingFinished.connect(self._commit)
        self.setToolTip(f"选择常用值，或输入 1 到 {presets[-1]} 之间的整数")
        auto.toggled.connect(self._automatic)
        self._automatic(auto.isChecked())

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isEnabled():
            painter = QPainter(self)
            icon("chevron").paint(painter, self.width() - 25, (self.height() - 16) // 2, 16, 16)
            painter.end()

    def _commit(self):
        if self.isEnabled():
            self.previous = self.value()
            self.setEditText(str(self.previous))

    def _automatic(self, enabled):
        if enabled:
            self._commit()
        self.setEnabled(not enabled)
        self.setEditText("自动" if enabled else str(self.previous))

    def value(self):
        text = self.currentText().strip()
        if text.isascii() and text.isdecimal() and 1 <= int(text) <= self.lineEdit().validator().top():
            return int(text)
        return self.previous


def automatic_mode(settings):
    auto = QCheckBox("自动选择分片和连接数")
    auto.setChecked(settings.get("auto_connections", True))
    return auto


def more_options(dialog, layout, extra):
    button = QToolButton()
    button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    button.setCursor(Qt.PointingHandCursor)
    button.setText(" 请求头与代理")
    button.setArrowType(Qt.RightArrow)
    button.setCheckable(True)
    layout.addWidget(button)
    layout.addWidget(extra)
    extra.hide()

    def toggle(expanded):
        button.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        extra.setVisible(expanded)
        dialog.adjustSize()

    button.toggled.connect(toggle)


def actions(dialog, caption):
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText(caption)
    buttons.button(QDialogButtonBox.Cancel).setText("取消")
    buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class AddTaskDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("新建下载任务")
        self.setMinimumWidth(620)
        self.setWindowIcon(icon("brand"))

        lay = editor_layout(self, "新建下载任务", "active")
        form = make_form()
        self.url_edit = QPlainTextEdit()
        self.url_edit.setPlaceholderText("每行一个链接，支持 HTTP、HTTPS、FTP 和磁力链接")
        self.url_edit.setFixedHeight(100)
        self.url_edit.setTabChangesFocus(True)
        form.addRow("下载链接", self.url_edit)

        self.mirror_cb = QCheckBox("将这些链接合并为同一文件的多个下载源")
        self.mirror_cb.setToolTip(
            "不勾选：每行链接各自创建独立下载任务（适合批量下载）\n勾选：所有链接指向同一个文件，作为镜像同时下载"
        )
        form.addRow("", self.mirror_cb)

        self.dir_edit = QLineEdit(
            settings.get("default_dir") or os.path.join(os.path.expanduser("~"), "Downloads")
        )
        browse_btn = QPushButton("浏览")
        browse_btn.clicked.connect(self.browse_dir)
        form.addRow("保存位置", control_row(self.dir_edit, browse_btn))

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("留空自动识别文件名")
        form.addRow("文件名", self.name_edit)

        self.auto_cb = automatic_mode(settings)
        self.split_combo = NumberChoice(settings["split"], (1, 2, 4, 8, 16, 32, 64), self.auto_cb)
        form.addRow("每任务分片数", control_row(self.split_combo, self.auto_cb))

        lay.addLayout(form)
        extra = QWidget()
        form = make_form(extra)
        self.referer_edit = QLineEdit(settings.get("referer", ""))
        self.referer_edit.setPlaceholderText("可选，防盗链 Referer，如 https://example.com/")
        form.addRow("Referer", self.referer_edit)

        self.ua_edit = QLineEdit(settings.get("user_agent", DEFAULT_UA))
        self.ua_edit.setCursorPosition(0)
        form.addRow("User-Agent", self.ua_edit)

        self.cookie_edit = QLineEdit()
        self.cookie_edit.setEchoMode(QLineEdit.Password)
        self.cookie_edit.setPlaceholderText("可选，Cookie（用于需要登录的链接）")
        form.addRow("Cookie", self.cookie_edit)

        self.proxy_edit = QLineEdit()
        self.proxy_edit.setPlaceholderText("留空使用全局代理，如需覆盖可填 http://127.0.0.1:7890")
        form.addRow("下载代理", self.proxy_edit)

        more_options(self, lay, extra)
        btn_row = QHBoxLayout()
        clip_btn = QPushButton("粘贴链接")
        clip_btn.setIcon(icon("replace"))
        clip_btn.clicked.connect(self.paste_clipboard)
        btn_row.addWidget(clip_btn)
        btn_row.addStretch()
        btn_row.addWidget(actions(self, "开始下载"))
        lay.addLayout(btn_row)

        # Auto-fill from clipboard if it contains links
        cb = QApplication.clipboard().text() if QApplication.clipboard() else ""
        if cb and ("http://" in cb or "https://" in cb or "magnet:" in cb):
            self.url_edit.setPlainText(cb.strip())

    def browse_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择保存位置", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    def paste_clipboard(self):
        cb = QApplication.clipboard().text() if QApplication.clipboard() else ""
        if cb:
            self.url_edit.setPlainText(cb.strip())

    def get_urls(self):
        raw = self.url_edit.toPlainText()
        urls = []
        for line in raw.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
        # dedupe preserving order
        return list(dict.fromkeys(urls))


class ReplaceUrlDialog(QDialog):
    def __init__(self, parent, info):
        """
        info: dict with keys: name, totalLength, completedLength, status, dir, old_urls
        """
        super().__init__(parent)
        self.info = info
        self.setWindowTitle("更换下载链接续传 - " + info.get("name", ""))
        self.setMinimumWidth(640)
        self.setWindowIcon(icon("brand"))
        lay = editor_layout(self, "换链续传", "replace")
        lay.setSpacing(11)
        done = int(info.get("completedLength") or 0)
        total = int(info.get("totalLength") or 0)
        status = STATUS_TEXT.get(info.get("status"), info.get("status", ""))
        card = QLabel(
            f"<b>{escape(info.get('name', '未知'))}</b>　{escape(status)}　"
            f"{format_size(done)} / {format_size(total)}<br>{escape(info.get('dir', ''))}"
        )
        card.setWordWrap(True)
        card.setObjectName("hint")
        lay.addWidget(card)
        form = make_form()
        self.old_urls_edit = QPlainTextEdit("\n".join(info.get("old_urls", [])))
        self.old_urls_edit.setReadOnly(True)
        self.old_urls_edit.setFocusPolicy(Qt.ClickFocus)
        self.old_urls_edit.setFixedHeight(56)
        form.addRow("原链接", self.old_urls_edit)
        self.new_urls_edit = QPlainTextEdit()
        self.new_urls_edit.setPlaceholderText("粘贴指向同一文件的新链接，每行一个")
        self.new_urls_edit.setFixedHeight(84)
        self.new_urls_edit.setTabChangesFocus(True)
        self.new_urls_edit.setFocus()
        form.addRow("新链接", self.new_urls_edit)
        lay.addLayout(form)

        mode_row = QHBoxLayout()
        self.radio_replace = QRadioButton("替换原链接")
        self.radio_replace.setChecked(True)
        self.radio_append = QRadioButton("保留原链接，追加镜像")
        mode_row.addWidget(self.radio_replace)
        mode_row.addWidget(self.radio_append)
        mode_row.addStretch()
        lay.addLayout(mode_row)

        adv_box = QWidget()
        form = make_form(adv_box)
        self.ref_edit = QLineEdit()
        self.ref_edit.setPlaceholderText("留空保持原设置不变；填入则覆盖原 Referer")
        form.addRow("新 Referer", self.ref_edit)
        self.cookie_edit = QLineEdit()
        self.cookie_edit.setEchoMode(QLineEdit.Password)
        self.cookie_edit.setPlaceholderText("同站点换链可沿用当前内核中的 Cookie，重启后需要重新填写")
        form.addRow("新 Cookie", self.cookie_edit)
        self.ua_edit = QLineEdit()
        self.ua_edit.setPlaceholderText("留空保持原 User-Agent 不变")
        form.addRow("新 User-Agent", self.ua_edit)
        self.proxy_edit = QLineEdit()
        self.proxy_edit.setPlaceholderText("留空保持原代理/全局代理；如 http://127.0.0.1:7890")
        form.addRow("新代理", self.proxy_edit)
        more_options(self, lay, adv_box)
        self.resume_cb = QCheckBox("校验新链接后从断点继续下载")
        self.resume_cb.setChecked(True)
        lay.addWidget(self.resume_cb)
        tip = QLabel()
        tip.setObjectName("muted")
        tip.setWordWrap(True)

        def explain(checked):
            self.radio_append.setEnabled(checked)
            if not checked:
                self.radio_replace.setChecked(True)
            tip.setText(
                "续传前核对文件大小并抽查已下载的内容。若不一致或无法校验，将保留原任务。"
                if checked else "仅使用一个新链接从头下载，另存为新文件。原文件和断点将保留。"
            )

        self.resume_cb.toggled.connect(explain)
        explain(True)
        lay.addWidget(tip)
        lay.addWidget(actions(self, "确认并下载"))

    def get_params(self):
        urls = []
        for line in self.new_urls_edit.toPlainText().splitlines():
            line = line.strip()
            if line:
                urls.append(line)
        return {
            "new_urls": list(dict.fromkeys(urls)),
            "keep_old": self.radio_append.isChecked(),
            "resume": self.resume_cb.isChecked(),
            "referer": self.ref_edit.text() or None,
            "cookie": self.cookie_edit.text() or None,
            "user_agent": self.ua_edit.text() or None,
            "proxy": self.proxy_edit.text() or None,
        }


def make_form_tab(tabs, title):
    page = QWidget()
    tabs.addTab(page, title)
    form = make_form(page)
    form.setContentsMargins(2, 22, 2, 6)
    return form


def hint(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setObjectName("hint")
    return label


class SettingsDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = dict(settings)
        self.setWindowTitle("AriaPlus 设置")
        self.setMinimumWidth(610)

        lay = editor_layout(self, "设置", "settings")
        tabs = QTabWidget()
        lay.addWidget(tabs)
        main_form, form, gl, advanced = (
            make_form_tab(tabs, title) for title in ("常规", "连接与速度", "浏览器扩展", "高级")
        )
        self.dir_edit = QLineEdit(settings.get("default_dir", ""))
        b = QPushButton("浏览")
        b.clicked.connect(lambda: self._pick_dir())
        main_form.addRow("默认下载目录", control_row(self.dir_edit, b))

        self.auto_cb = automatic_mode(settings)
        form.addRow("连接策略", self.auto_cb)
        self.split_combo = NumberChoice(settings["split"], (1, 2, 4, 8, 16, 32, 64), self.auto_cb)
        self.conn_combo = NumberChoice(settings["max_conn_per_server"], (1, 2, 4, 6, 8, 12, 16), self.auto_cb)
        self.min_combo = NumberChoice(
            settings["min_split_mb"], (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024), self.auto_cb
        )
        form.addRow("每任务分片数", self.split_combo)
        form.addRow("单服务器连接上限", self.conn_combo)
        form.addRow("最小分片大小", self.min_combo)
        size_unit = inline_unit(self.min_combo.lineEdit(), "MB")
        size_unit.setHidden(self.auto_cb.isChecked())
        self.auto_cb.toggled.connect(size_unit.setHidden)
        self.min_combo.setAccessibleName("最小分片大小，单位 MB")

        self.active_spin = QSpinBox()
        self.active_spin.setRange(1, 50)
        self.active_spin.setValue(int(settings.get("max_active", 5)))
        main_form.addRow("同时下载任务数", steps(self.active_spin))

        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 10**8)
        self.limit_spin.setValue(int(settings.get("global_speed_limit_kb", 0)))
        self.limit_spin.setAccessibleName("全局限速，单位 KB/s")
        inline_unit(self.limit_spin.lineEdit(), "KB/s")
        limit_row = QVBoxLayout()
        limit_row.setSpacing(4)
        limit_row.addLayout(steps(self.limit_spin))
        limit_help = QLabel("设为 0 时不限速")
        limit_help.setObjectName("muted")
        self.limit_spin.setAccessibleDescription(limit_help.text())
        limit_row.addWidget(limit_help)
        main_form.addRow("全局限速", limit_row)

        self.proxy_edit = QLineEdit(settings.get("proxy", ""))
        self.proxy_edit.setPlaceholderText("留空直连，如 http://127.0.0.1:7890")
        pbtn = QPushButton("填入 7890")
        pbtn.clicked.connect(lambda: self.proxy_edit.setText("http://127.0.0.1:7890"))
        form.addRow("全局代理", control_row(self.proxy_edit, pbtn))
        advice = hint("")
        form.addRow(advice)

        def describe():
            if self.auto_cb.isChecked():
                text = "按文件大小选择最多 1–16 个连接。大小未知时上限为 8，最小分片为 4 MB。实际连接数由服务器和可拆分范围决定。"
            else:
                cap = min(self.split_combo.value(), self.conn_combo.value())
                threshold = 2 * self.min_combo.value()
                text = f"可直接输入。单台服务器最多 {cap} 个连接，小于 {threshold} MB 的范围不再拆分。"
            advice.setText(text)

        self.auto_cb.toggled.connect(describe)
        for combo in (self.split_combo, self.conn_combo, self.min_combo):
            combo.currentTextChanged.connect(describe)
        describe()
        self.close_tray_cb = QCheckBox("关闭窗口后缩至系统托盘并继续下载")
        self.close_tray_cb.setChecked(bool(settings.get("close_to_tray", True)))
        main_form.addRow("关闭行为", self.close_tray_cb)
        main_form.addRow(hint("再次启动 AriaPlus 可恢复窗口。要完全退出，请右键点击托盘图标并选择「退出」。"))

        self.software = parent.app_updates
        edition = "安装版" if self.software.installed else "便携版"
        self.check_app = QPushButton()
        self.check_app.setAutoDefault(False)
        self.check_app.clicked.connect(self.update_app)
        self.skip_app = QPushButton("暂不更新")
        self.skip_app.setAutoDefault(False)
        self.skip_app.clicked.connect(self.software.defer)
        advanced.addRow("软件版本", control_row(QLabel(f"{edition}  {VERSION}"), self.skip_app, self.check_app))
        self.app_info = hint("")
        self.app_info.setTextFormat(Qt.PlainText)
        advanced.addRow(self.app_info)
        self.auto_update = QCheckBox("每天自动检查软件更新，下载前询问我", self)
        self.auto_update.setChecked(settings.get("check_app_updates", True))
        if self.software.installed:
            advanced.addRow("", self.auto_update)
        else:
            self.auto_update.hide()
        self.software.changed.connect(self.refresh_app)
        self.refresh_app()
        if self.software.available:
            tabs.setCurrentIndex(3)
        self.updates = parent.engine_updates
        self.version_label = QLabel()
        self.check_engine = QPushButton()
        self.check_engine.setAutoDefault(False)
        self.check_engine.clicked.connect(self.updates.run)
        self.skip_engine = QPushButton("暂不更新")
        self.skip_engine.setAutoDefault(False)
        self.skip_engine.clicked.connect(self.updates.defer)
        advanced.addRow("下载引擎", control_row(self.version_label, self.skip_engine, self.check_engine))
        self.update_info = hint("")
        self.update_info.setTextFormat(Qt.PlainText)
        advanced.addRow(self.update_info)
        self.updates.changed.connect(self.refresh_update)
        self.refresh_update()
        self.ua_edit = QLineEdit(settings.get("user_agent", DEFAULT_UA))
        self.ua_edit.setCursorPosition(0)
        advanced.addRow("默认 User-Agent", self.ua_edit)
        self.browser_cb = QCheckBox("启动时自动连接 Chrome 扩展")
        self.browser_cb.setChecked(settings.get("browser_enabled", True))
        gl.addRow(self.browser_cb)
        gl.addRow("当前状态", QLabel(parent.browser_status))
        gl.addRow(
            hint(
                "在 Chrome 的扩展程序页面加载程序目录里的 extension 文件夹。保持 AriaPlus 运行即可自动连接，下载前会弹窗确认。"
            )
        )
        note = QLabel("多个副本共用一个连接，最后启用的副本生效。取消勾选并保存可移除当前副本的注册。")
        note.setWordWrap(True)
        note.setObjectName("muted")
        gl.addRow(note)
        lay.addWidget(actions(self, "保存"))

    def refresh_app(self):
        state = self.software
        self.check_app.setText(state.caption)
        self.check_app.setEnabled(not state.busy)
        self.skip_app.setVisible(bool(state.available and not state.busy))
        self.app_info.setText(state.message)

    def update_app(self):
        state = self.software
        if not state.ready:
            state.run()
        elif not state.installed:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(state.ready.parent))):
                self.app_info.setText(str(state.ready))
        elif self.updates.busy:
            self.app_info.setText("请等待引擎更新结束，再安装软件。")
        else:
            self.reject()
            self.parent().install_on_exit = state.available
            self.parent().quit_app()

    def refresh_update(self):
        state = self.updates
        self.version_label.setText("aria2 " + state.current)
        self.check_engine.setText(state.caption)
        self.check_engine.setEnabled(not state.busy and not state.ready)
        self.skip_engine.setVisible(bool(state.available and not state.busy))
        self.update_info.setText(state.message)

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择默认下载目录", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    def result_settings(self):
        s = dict(self.settings)
        s.update(
            {
                "default_dir": self.dir_edit.text().strip(),
                "split": self.split_combo.value(),
                "max_conn_per_server": self.conn_combo.value(),
                "max_active": self.active_spin.value(),
                "min_split_mb": self.min_combo.value(),
                "global_speed_limit_kb": self.limit_spin.value(),
                "proxy": self.proxy_edit.text().strip(),
                "user_agent": self.ua_edit.text().strip() or DEFAULT_UA,
                "close_to_tray": self.close_tray_cb.isChecked(),
                "auto_connections": self.auto_cb.isChecked(),
                "browser_enabled": self.browser_cb.isChecked(),
                "check_app_updates": self.auto_update.isChecked(),
            }
        )
        return s


class DetailDialog(QDialog):
    def __init__(self, parent, st, old_urls):
        super().__init__(parent)
        self.setWindowTitle("任务详情与链接状态")
        self.setMinimumWidth(720)
        self.setMinimumHeight(460)
        lay = editor_layout(self, "任务详情", "file")
        files = st.get("files") or []
        name = os.path.basename(files[0]["path"]) if files and files[0].get("path") else st.get("gid", "")
        lay.addWidget(QLabel(f"<b>文件：</b>{escape(name)}"))
        lay.addWidget(QLabel(f"<b>保存目录：</b>{escape(st.get('dir', ''))}"))
        lay.addWidget(
            QLabel(
                f"<b>状态：</b>{STATUS_TEXT.get(st.get('status'), st.get('status'))}　"
                f"<b>已下载：</b>{format_size(st.get('completedLength'))} / {format_size(st.get('totalLength'))}"
            )
        )
        if st.get("errorMessage"):
            err = QLabel(
                f'<span style="color:#dc2626"><b>错误信息：</b>{escape(st.get("errorMessage"))}</span>'
            )
            err.setWordWrap(True)
            lay.addWidget(err)
        lay.addWidget(QLabel(f"<b>当前源列表（去重后 {len(old_urls)} 个）：</b>"))
        tv = QPlainTextEdit("\n".join(old_urls))
        tv.setReadOnly(True)
        lay.addWidget(tv)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.clicked.connect(lambda *a: self.close())
        lay.addWidget(bb)
