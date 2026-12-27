"""Task editors use copies of the settings and the latest published task snapshot."""

import json
import os
import secrets
from html import escape

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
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


class AddTaskDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("新建下载任务")
        self.setMinimumWidth(620)
        self.setWindowIcon(icon("brand"))

        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        self.url_edit = QPlainTextEdit()
        self.url_edit.setPlaceholderText(
            "请输入下载链接（HTTP / HTTPS / FTP / 磁力链均可），每行一个可批量添加..."
        )
        self.url_edit.setFixedHeight(110)
        form.addRow("下载链接 *:", self.url_edit)

        self.mirror_cb = QCheckBox("将上方所有链接合并为同一文件的镜像源（多源同时下载加速）")
        self.mirror_cb.setToolTip(
            "不勾选：每行链接各自创建独立下载任务（适合批量下载）\n勾选：所有链接指向同一个文件，作为镜像同时下载"
        )
        form.addRow("", self.mirror_cb)

        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(
            settings.get("default_dir") or os.path.join(os.path.expanduser("~"), "Downloads")
        )
        browse_btn = QPushButton("浏览...")
        browse_btn.clicked.connect(self.browse_dir)
        dir_row.addWidget(self.dir_edit)
        dir_row.addWidget(browse_btn)
        dir_w = QWidget()
        dir_w.setLayout(dir_row)
        form.addRow("保存位置:", dir_w)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("留空则自动从链接或服务器响应头识别文件名")
        form.addRow("文件名:", self.name_edit)

        self.split_spin = QSpinBox()
        self.split_spin.setRange(1, 64)
        self.split_spin.setValue(int(settings.get("split", 16)))
        form.addRow("每任务分片数", self.split_spin)

        lay.addLayout(form)
        advanced = QToolButton()
        advanced.setText("更多选项   ·   请求头与代理")
        advanced.setCheckable(True)
        advanced.setStyleSheet("QToolButton {color:#305fea; border:0; padding:5px;}")
        lay.addWidget(advanced)
        extra = QWidget()
        form = QFormLayout(extra)
        form.setSpacing(8)
        form.setContentsMargins(0, 0, 0, 0)
        self.referer_edit = QLineEdit(settings.get("referer", ""))
        self.referer_edit.setPlaceholderText("可选，防盗链 Referer，如 https://example.com/")
        form.addRow("Referer:", self.referer_edit)

        self.ua_edit = QLineEdit(settings.get("user_agent", DEFAULT_UA))
        form.addRow("User-Agent:", self.ua_edit)

        self.cookie_edit = QLineEdit()
        self.cookie_edit.setEchoMode(QLineEdit.Password)
        self.cookie_edit.setPlaceholderText("可选，Cookie（用于需要登录的链接）")
        form.addRow("Cookie:", self.cookie_edit)

        self.proxy_edit = QLineEdit()
        self.proxy_edit.setPlaceholderText("留空使用全局代理，如需覆盖可填 http://127.0.0.1:7890")
        form.addRow("下载代理:", self.proxy_edit)

        lay.addWidget(extra)
        extra.setVisible(False)
        advanced.toggled.connect(extra.setVisible)
        advanced.toggled.connect(lambda *_: self.adjustSize())

        btn_row = QHBoxLayout()
        clip_btn = QPushButton("从剪贴板粘贴链接")
        clip_btn.clicked.connect(self.paste_clipboard)
        btn_row.addWidget(clip_btn)
        btn_row.addStretch()
        lay.addLayout(btn_row)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("开始下载")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.button(QDialogButtonBox.Ok).setObjectName("primary")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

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
        self.resize(670, 510)
        self.setWindowIcon(icon("brand"))

        lay = QVBoxLayout(self)

        # Info card
        card = QFrame()
        card.setStyleSheet(
            "QFrame { background: #f3f6fc; border: 1px solid #dbe6fa; border-radius: 8px; } "
            "QLabel { border: none; background: transparent; }"
        )
        cl = QVBoxLayout(card)
        done = int(info.get("completedLength") or 0)
        total = int(info.get("totalLength") or 0)
        pct = (done / total * 100.0) if total > 0 else 0.0
        st_text = STATUS_TEXT.get(info.get("status"), info.get("status", ""))
        cl.addWidget(QLabel(f"<b>文件：</b>{escape(info.get('name', '未知'))}"))
        cl.addWidget(
            QLabel(
                f"<b>当前进度：</b>{format_size(done)} / {format_size(total)} "
                f"（已下载 {pct:.2f}%）　<b>状态：</b>{st_text}"
            )
        )
        cl.addWidget(QLabel(f"<b>保存目录：</b>{escape(info.get('dir', ''))}"))
        for label in card.findChildren(QLabel):
            label.setWordWrap(True)
        lay.addWidget(card)

        lay.addWidget(QLabel("当前原链接："))
        self.old_urls_edit = QPlainTextEdit("\n".join(info.get("old_urls", [])))
        self.old_urls_edit.setReadOnly(True)
        self.old_urls_edit.setFixedHeight(72)
        self.old_urls_edit.setStyleSheet("color: #6b7280;")
        lay.addWidget(self.old_urls_edit)

        lay.addWidget(QLabel("<b>新下载链接 *</b>（支持粘贴多个新链接，一行一个；多个镜像可同时加速）："))
        self.new_urls_edit = QPlainTextEdit()
        self.new_urls_edit.setPlaceholderText(
            "在此粘贴新的有效下载链接...\n例如原直链 403 过期后，复制新直链粘贴到这里"
        )
        self.new_urls_edit.setFixedHeight(95)
        lay.addWidget(self.new_urls_edit)

        mode_row = QHBoxLayout()
        self.radio_replace = QRadioButton("完全替换为新链接（推荐）")
        self.radio_replace.setChecked(True)
        self.radio_append = QRadioButton("保留旧链接，把新链接追加为镜像")
        mode_row.addWidget(self.radio_replace)
        mode_row.addWidget(self.radio_append)
        mode_row.addStretch()
        lay.addLayout(mode_row)

        # Advanced headers for expired-URL scenarios
        adv_btn = QToolButton()
        adv_btn.setText("展开高级选项   ·   请求头与代理")
        adv_btn.setCheckable(True)
        adv_btn.setStyleSheet(
            "QToolButton { border: none; color: #2563eb; font-weight: bold; padding: 4px 0; }"
        )
        adv_box = QWidget()
        form = QFormLayout(adv_box)
        form.setContentsMargins(0, 4, 0, 4)
        self.ref_edit = QLineEdit()
        self.ref_edit.setPlaceholderText("留空保持原设置不变；填入则覆盖原 Referer")
        form.addRow("新 Referer:", self.ref_edit)
        self.cookie_edit = QLineEdit()
        self.cookie_edit.setEchoMode(QLineEdit.Password)
        self.cookie_edit.setPlaceholderText("同站点换链可沿用当前内核中的 Cookie，重启后需要重新填写")
        form.addRow("新 Cookie:", self.cookie_edit)
        self.ua_edit = QLineEdit()
        self.ua_edit.setPlaceholderText("留空保持原 User-Agent 不变")
        form.addRow("新 User-Agent:", self.ua_edit)
        self.proxy_edit = QLineEdit()
        self.proxy_edit.setPlaceholderText("留空保持原代理/全局代理；如 http://127.0.0.1:7890")
        form.addRow("新代理:", self.proxy_edit)
        adv_box.setVisible(False)

        def toggle_adv(checked):
            adv_box.setVisible(checked)
            adv_btn.setText(
                ("▾" if checked else "▸") + " 高级选项：同步更新 Referer / Cookie / UA（直链过期时常需要）"
            )
            self.adjustSize()

        adv_btn.toggled.connect(toggle_adv)
        lay.addWidget(adv_btn)
        lay.addWidget(adv_box)

        self.resume_cb = QCheckBox("接着上次进度下载（取消勾选将另存新文件，保留原断点）")
        self.resume_cb.setChecked(True)
        lay.addWidget(self.resume_cb)

        tip = QLabel(
            "说明：换链会复用本地 .aria2 断点记录接着下载。请确保新旧链接指向的是同一个文件内容；"
            "若服务器不支持断点续传(Range)，部分分片可能需要少量重新校验。"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #6b7280; font-size: 12px;")
        lay.addWidget(tip)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("换链接并继续下载")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.button(QDialogButtonBox.Ok).setObjectName("primary")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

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


class SettingsDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = dict(settings)
        self.setWindowTitle("AriaPlus 设置")
        self.setMinimumWidth(610)

        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)
        general, network, browser = QWidget(), QWidget(), QWidget()
        tabs.addTab(general, "常规")
        tabs.addTab(network, "连接与速度")
        tabs.addTab(browser, "浏览器扩展")
        main_form = QFormLayout(general)
        form = QFormLayout(network)
        for group in (main_form, form):
            group.setSpacing(14)
            group.setContentsMargins(14, 22, 14, 14)
        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(settings.get("default_dir", ""))
        b = QPushButton("浏览...")
        b.clicked.connect(lambda: self._pick_dir())
        dir_row.addWidget(self.dir_edit)
        dir_row.addWidget(b)
        w = QWidget()
        w.setLayout(dir_row)
        main_form.addRow("默认下载目录", w)

        self.split_spin = QSpinBox()
        self.split_spin.setRange(1, 64)
        self.split_spin.setValue(int(settings.get("split", 16)))
        form.addRow("每任务分片数", self.split_spin)

        self.conn_spin = QSpinBox()
        self.conn_spin.setRange(1, 16)
        self.conn_spin.setValue(int(settings.get("max_conn_per_server", 16)))
        form.addRow("每台服务器连接上限", self.conn_spin)

        self.active_spin = QSpinBox()
        self.active_spin.setRange(1, 50)
        self.active_spin.setValue(int(settings.get("max_active", 5)))
        form.addRow("同时下载任务数:", self.active_spin)

        self.min_split_spin = QSpinBox()
        self.min_split_spin.setRange(1, 1024)
        self.min_split_spin.setValue(int(settings.get("min_split_mb", 4)))
        self.min_split_spin.setSuffix(" MB")
        self.min_split_spin.setToolTip("aria2 最小分片大小（最小 1MB），小文件会按此值自动减少分段数")
        form.addRow("最小分片大小:", self.min_split_spin)

        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 10**8)
        self.limit_spin.setValue(int(settings.get("global_speed_limit_kb", 0)))
        self.limit_spin.setSuffix(" KB/s（0 为不限速）")
        form.addRow("全局限速:", self.limit_spin)

        proxy_row = QHBoxLayout()
        self.proxy_edit = QLineEdit(settings.get("proxy", ""))
        self.proxy_edit.setPlaceholderText("可选，如 http://127.0.0.1:7890，留空直连；任务可单独指定代理")
        pbtn = QPushButton("填入 7890")
        pbtn.clicked.connect(lambda: self.proxy_edit.setText("http://127.0.0.1:7890"))
        proxy_row.addWidget(self.proxy_edit)
        proxy_row.addWidget(pbtn)
        pw = QWidget()
        pw.setLayout(proxy_row)
        form.addRow("全局下载代理:", pw)

        self.ua_edit = QLineEdit(settings.get("user_agent", DEFAULT_UA))
        form.addRow("默认 User-Agent:", self.ua_edit)

        self.close_tray_cb = QCheckBox("点击关闭按钮时最小化到系统托盘继续下载")
        self.close_tray_cb.setChecked(bool(settings.get("close_to_tray", True)))
        main_form.addRow("", self.close_tray_cb)

        self.aria2_path_edit = QLineEdit(settings.get("aria2_path", ""))
        self.aria2_path_edit.setPlaceholderText("留空使用内置 aria2，重启后生效")
        main_form.addRow("自定义内核", self.aria2_path_edit)
        main_form.addRow(QLabel("同一服务器最多使用 16 个连接，可在连接与速度中设置。"))
        gl = QFormLayout(browser)
        gl.setSpacing(14)
        gl.setContentsMargins(14, 22, 14, 14)
        gl.addRow(QLabel("复制当前配置后，在浏览器扩展的设置中粘贴并保存。"))
        b_row = QHBoxLayout()
        self.bridge_port_spin = QSpinBox()
        self.bridge_port_spin.setRange(1024, 65535)
        self.bridge_port_spin.setValue(int(settings.get("bridge_port", 19527)))
        b_row.addWidget(self.bridge_port_spin)
        b_row.addWidget(QLabel("(修改端口重启后生效)"))
        bw = QWidget()
        bw.setLayout(b_row)
        gl.addRow("扩展通信端口:", bw)

        t_row = QHBoxLayout()
        self.bridge_token_edit = QLineEdit(settings.get("bridge_token", ""))
        gen_b = QPushButton("随机生成")
        gen_b.clicked.connect(lambda: self.bridge_token_edit.setText(secrets.token_hex(12)))
        t_row.addWidget(self.bridge_token_edit)
        t_row.addWidget(gen_b)
        tw = QWidget()
        tw.setLayout(t_row)
        gl.addRow("安全令牌 Token:", tw)

        cp_btn = QPushButton("一键复制扩展连接配置（JSON，直接粘贴到扩展弹窗）")
        cp_btn.clicked.connect(self.copy_bridge_config)
        gl.addRow("", cp_btn)
        self._cp_btn = cp_btn
        self.bridge_token_edit.setEchoMode(QLineEdit.Password)
        gl.addRow(QLabel("修改端口后需要重启，重新生成令牌后需要保存设置。"))
        gl.addRow(QLabel("本次运行端口   " + str(parent.effective_bridge_port or "未连接")))

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("保存")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.button(QDialogButtonBox.Ok).setObjectName("primary")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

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
        self._cp_btn.setText("已复制到剪贴板！打开扩展弹窗粘贴即可")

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
        lay = QVBoxLayout(self)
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
