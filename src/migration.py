"""One-time, opt-in import of the portable profile before the installed app starts."""

import tempfile
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QDialog, QFileDialog, QLineEdit, QMessageBox, QPushButton

import native
from dialogs import control_row, editor_layout, hint
from engine import clean_session
from options import defaults, normalize
from service import load_json, save_json
from widgets import STYLE


def import_profile(source, target):
    """Commit a complete new profile or nothing. Do not import binaries, locks or IPC state."""
    source = source.resolve()
    if not (source / "config.json").is_file():
        source = source / "data"
    if not (source / "config.json").is_file():
        raise ValueError("未找到 config.json，请选择旧版程序目录或它的 data 文件夹。")
    if target.exists():
        raise ValueError("安装版已有数据，已停止导入。")
    lock = QLockFile(str(source / "desktop.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise ValueError("无法锁定旧版数据，请先从托盘退出旧版并检查目录权限。")
    try:
        cfg = normalize(load_json(source / "config.json"))
        meta = load_json(source / "meta.json")
        for task in meta.values():
            if not isinstance(task, dict):
                raise ValueError("旧版任务记录格式错误。")
            task.pop("cookie", None)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix="import-") as folder:
            stage = Path(folder) / "profile"
            engine = stage / "engine_data"
            engine.mkdir(parents=True)
            save_json(stage / "config.json", {key: cfg[key] for key in defaults()})
            save_json(stage / "meta.json", meta)
            for name in ("aria2.pending", "aria2.session"):
                path = source / "engine_data" / name
                if path.is_file():
                    (engine / "aria2.session").write_bytes(clean_session(path.read_bytes()))
                    break
            stage.rename(target)
    finally:
        lock.unlock()


class Welcome(QDialog):
    def __init__(self, target, previous):
        super().__init__()
        self.target = target
        self.setStyleSheet(STYLE)
        self.setWindowTitle("欢迎使用 AriaPlus")
        self.setMinimumWidth(526)
        layout = editor_layout(self, "首次使用安装版", "brand")
        layout.addWidget(hint("可以从旧版导入设置、下载记录和未完成任务。下载文件保留在原位置。"))
        self.path = QLineEdit(str(previous) if previous else "")
        self.path.setPlaceholderText("选择旧版 AriaPlus 或 data 文件夹")
        browse = QPushButton("浏览")
        browse.clicked.connect(self.browse)
        layout.addLayout(control_row(self.path, browse))
        layout.addWidget(hint("只导入你信任的本机数据。请先退出旧版，导入后避免用两份程序同时下载同一文件。"))
        layout.addSpacing(4)
        start = QPushButton("全新开始")
        start.clicked.connect(self.accept)
        self.copy = QPushButton("导入并启动")
        self.copy.setObjectName("primary")
        self.copy.setDefault(True)
        self.copy.setEnabled(bool(previous))
        self.path.textChanged.connect(lambda text: self.copy.setEnabled(bool(text.strip())))
        self.copy.clicked.connect(self.migrate)
        row = control_row(start, self.copy)
        row.insertStretch(0)
        layout.addLayout(row)

    def browse(self):
        choice = QFileDialog.getExistingDirectory(self, "选择旧版 AriaPlus 或 data 文件夹")
        if choice:
            self.path.setText(choice)

    def migrate(self):
        try:
            import_profile(Path(self.path.text().strip()), self.target)
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "未导入数据", str(exc))
            return
        self.accept()


def first_launch():
    target = native.installed_profile()
    if (target / "config.json").exists():
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(target.parent / "import.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.information(None, "AriaPlus", "请先完成已打开的首次启动向导。")
        return False
    try:
        if target.is_dir() and not any(target.iterdir()):
            target.rmdir()
        if not target.exists():
            if Welcome(target, native.previous_profile()).exec() != QDialog.Accepted:
                return False
            target.mkdir(exist_ok=True)
        return True
    finally:
        lock.unlock()
