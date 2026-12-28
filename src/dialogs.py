"""Task editors use copies of the settings and the latest published task snapshot."""

import json
import os
import secrets
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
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

from options import DEFAULT_UA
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

        self.split_spin = QSpinBox()
        self.split_spin.setRange(1, 64)
        self.split_spin.setValue(int(settings.get("split", 16)))
        form.addRow("每任务分片数", steps(self.split_spin))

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
        self.resume_cb = QCheckBox("从上次进度继续下载")
        self.resume_cb.setChecked(True)
        lay.addWidget(self.resume_cb)
        tip = QLabel("请确保新旧链接的文件内容一致。取消勾选将另存为新文件，保留原断点。")
        tip.setObjectName("muted")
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

        self.split_spin = QSpinBox()
        self.split_spin.setRange(1, 64)
        self.split_spin.setValue(int(settings.get("split", 16)))
        form.addRow("每任务分片数", steps(self.split_spin))

        self.conn_spin = QSpinBox()
        self.conn_spin.setRange(1, 16)
        self.conn_spin.setValue(int(settings.get("max_conn_per_server", 16)))
        form.addRow("每台服务器连接上限", steps(self.conn_spin))

        self.active_spin = QSpinBox()
        self.active_spin.setRange(1, 50)
        self.active_spin.setValue(int(settings.get("max_active", 5)))
        main_form.addRow("同时下载任务数", steps(self.active_spin))

        self.min_split_spin = QSpinBox()
        self.min_split_spin.setRange(1, 1024)
        self.min_split_spin.setValue(int(settings.get("min_split_mb", 4)))
        self.min_split_spin.setSuffix(" MB")
        self.min_split_spin.setToolTip("aria2 最小分片大小（最小 1MB），小文件会按此值自动减少分段数")
        form.addRow("最小分片大小", steps(self.min_split_spin))

        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 10**8)
        self.limit_spin.setValue(int(settings.get("global_speed_limit_kb", 0)))
        self.limit_spin.setSuffix(" KB/s（0 为不限速）")
        main_form.addRow("全局限速", steps(self.limit_spin))

        self.proxy_edit = QLineEdit(settings.get("proxy", ""))
        self.proxy_edit.setPlaceholderText("留空直连，如 http://127.0.0.1:7890")
        pbtn = QPushButton("填入 7890")
        pbtn.clicked.connect(lambda: self.proxy_edit.setText("http://127.0.0.1:7890"))
        form.addRow("全局代理", control_row(self.proxy_edit, pbtn))
        form.addRow(hint("每个任务可同时下载多个分片。单台服务器最多允许 16 个连接，小文件会自动减少分片。"))
        self.close_tray_cb = QCheckBox("关闭窗口后缩至系统托盘并继续下载")
        self.close_tray_cb.setChecked(bool(settings.get("close_to_tray", True)))
        main_form.addRow("关闭行为", self.close_tray_cb)
        main_form.addRow(hint("再次启动 AriaPlus 可恢复窗口。要完全退出，请右键点击托盘图标并选择「退出」。"))

        advanced.addRow(
            hint(
                "AriaPlus 内置 aria2 下载引擎，负责分片下载和断点续传。只有需要使用其他版本时才需选择可信的 aria2c.exe，重启后生效。"
            )
        )
        self.aria2_path_edit = QLineEdit(settings.get("aria2_path", ""))
        self.aria2_path_edit.setPlaceholderText("默认使用内置 aria2")
        choose = QPushButton("选择文件")
        choose.clicked.connect(self._pick_engine)
        reset = QPushButton("使用内置")
        reset.clicked.connect(self.aria2_path_edit.clear)
        advanced.addRow("下载引擎", control_row(self.aria2_path_edit, choose, reset))
        self.ua_edit = QLineEdit(settings.get("user_agent", DEFAULT_UA))
        self.ua_edit.setCursorPosition(0)
        advanced.addRow("默认 User-Agent", self.ua_edit)
        gl.addRow(hint("复制连接配置，在浏览器扩展中粘贴并保存。扩展会在提交任务前弹窗确认。"))
        self.bridge_port_spin = QSpinBox()
        self.bridge_port_spin.setRange(1024, 65535)
        self.bridge_port_spin.setValue(int(settings.get("bridge_port", 19527)))
        current_port = QLabel("当前端口   " + str(parent.effective_bridge_port or "未连接"))
        gl.addRow("通信端口", steps(self.bridge_port_spin, current_port))

        self.bridge_token_edit = QLineEdit(settings.get("bridge_token", ""))
        gen_b = QPushButton("随机生成")
        gen_b.clicked.connect(lambda: self.bridge_token_edit.setText(secrets.token_hex(12)))
        gl.addRow("安全令牌", control_row(self.bridge_token_edit, gen_b))
        self.bridge_token_edit.setEchoMode(QLineEdit.Password)
        self._cp_btn = QPushButton("复制扩展连接配置")
        self._cp_btn.clicked.connect(self.copy_bridge_config)
        gl.addRow("", self._cp_btn)
        note = QLabel("修改端口后请重启。重新生成令牌后请保存设置，并重新配对扩展。")
        note.setObjectName("muted")
        gl.addRow(note)
        lay.addWidget(actions(self, "保存"))

    def _pick_engine(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 aria2 下载引擎", self.aria2_path_edit.text(), "aria2 (aria2c.exe);;程序 (*.exe)"
        )
        if path:
            self.aria2_path_edit.setText(os.path.normpath(path))

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择默认下载目录", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    def copy_bridge_config(self):
        port = self.parent().effective_bridge_port or self.bridge_port_spin.value()
        obj = json.dumps(
            {
                "bridge_url": f"http://127.0.0.1:{port}",
                "token": self.bridge_token_edit.text().strip(),
            },
            ensure_ascii=False,
            indent=2,
        )
        QApplication.clipboard().setText(obj)
        self._cp_btn.setText("已复制，请粘贴到扩展中")

    def result_settings(self):
        s = dict(self.settings)
        s.update(
            {
                "default_dir": self.dir_edit.text().strip(),
                "split": self.split_spin.value(),
                "max_conn_per_server": self.conn_spin.value(),
                "max_active": self.active_spin.value(),
                "min_split_mb": self.min_split_spin.value(),
                "global_speed_limit_kb": self.limit_spin.value(),
                "proxy": self.proxy_edit.text().strip(),
                "user_agent": self.ua_edit.text().strip() or DEFAULT_UA,
                "close_to_tray": self.close_tray_cb.isChecked(),
                "aria2_path": self.aria2_path_edit.text().strip(),
                "bridge_port": self.bridge_port_spin.value(),
                "bridge_token": self.bridge_token_edit.text().strip()
                or self.settings.get("bridge_token", ""),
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
