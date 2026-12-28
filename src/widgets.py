"""AriaPlus reusable Qt drawing and visual styles."""

from collections import deque
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QTreeWidgetItem, QWidget

BLUE = "#305fea"
STATUS_TEXT = {
    "active": "下载中",
    "waiting": "等待中",
    "complete": "已完成",
    "error": "下载失败",
    "paused": "已暂停",
    "notlive": "待续传",
    "removed": "已移除",
    "stopped": "已停止",
}
COLORS = {
    "active": BLUE,
    "complete": "#008267",
    "error": "#d64b41",
    "paused": "#a46608",
    "notlive": "#a46608",
    "waiting": "#64748b",
}
PATHS = {
    "chevron": "M6 9l6 6 6-6",
    "plus": "M12 5v14M5 12h14",
    "all": "M4 5h16v14H4z M4 10h16 M10 10v9",
    "active": "M12 3v12m-5-5 5 5 5-5 M4 15v4q0 2 2 2h12q2 0 2-2v-4",
    "up": "M12 20V4M6 10l6-6 6 6",
    "down": "M12 4v16m-6-6 6 6 6-6",
    "complete": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M7.5 12l3 3L17 8.5",
    "error": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 7v6m0 4v.1",
    "paused": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9.5 8.5v7m5-7v7",
    "pause": "M8 5v14m8-14v14",
    "resume": "M6 4.5V20l13-8z",
    "replace": "M9 14.9l6-6M7.5 9 5 11.5a5.3 5.3 0 0 0 7.5 7.5l2.4-2.4M16.5 15l2.5-2.5A5.3 5.3 0 0 0 11.5 5L9 7.5",
    "folder": "M2.5 6q0-2 2-2H10l2.5 3H20q2 0 2 2v9q0 2-2 2H4.5q-2 0-2-2zM3 10h18",
    "remove": "M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
    "settings": "M4 6h5m4 0h7M4 12h10m4 0h2M4 18h2m4 0h10 M13 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M18 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M10 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
    "empty": "M4 14h4l2 3h4l2-3h4M7 6H5L2 15v5q0 2 2 2h16q2 0 2-2v-5l-3-9h-2M12 2v10m-3-3 3 3 3-3",
    "browser": "M3 4h18v16H3zM3 9h18M6 6.5h.3m2.4 0h.3",
    "file": "M5 3h9l5 5v13H5zM14 3v6h5M9 13h6m-6 4h4",
    "video": "M3 5h18v14H3zM10 9l5 3-5 3z",
    "archive": "M3 4h18v5H3zM5 9v11h14V9M10 13h4",
    "music": "M9 17V6l11-2v11M9 17a3 3 0 1 1-6 0 3 3 0 1 1 6 0M20 15a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
}


@lru_cache(maxsize=96)
def icon(key, color="#50617b"):
    brand = key == "brand"
    path = PATHS["active" if brand else key]
    size = 128 if brand else 64
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    background = '<rect width="24" height="24" rx="7" fill="#305fea"/>' if brand else ""
    stroke = "#ffffff" if brand else color
    transform = 'transform="translate(3.6 3.6) scale(.7)"' if brand else ""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{background}'
        f'<path d="{path}" {transform} stroke="{stroke}" stroke-width="{2.6 if brand else 1.8}" '
        'stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>'
    )
    painter = QPainter(pm)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return QIcon(pm)


def file_icon(name):
    suffix = Path(name).suffix.lower()
    if suffix in (".zip", ".rar", ".7z", ".gz", ".tar", ".iso"):
        return "archive", "#b7711b", "#fff3db"
    if suffix in (".mp4", ".webm", ".mkv", ".mov", ".avi"):
        return "video", "#8750d3", "#f2eafe"
    if suffix in (".flac", ".m4a", ".mp3", ".wav", ".ogg"):
        return "music", "#00866b", "#ddf5ee"
    if suffix == ".pdf":
        return "file", "#cd503a", "#ffebe7"
    return "file", BLUE, "#e8f0ff"


class TransferGraph(QWidget):
    def __init__(self):
        super().__init__()
        self.samples = deque([0] * 48, maxlen=48)
        self.setFixedHeight(46)

    def push(self, speed):
        if speed or any(self.samples):
            self.samples.append(speed)
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height() - 2
        p.setPen(QPen(QColor("#415271"), 1, Qt.DotLine))
        for y in (5, h // 2, h):
            p.drawLine(0, y, w, y)
        scale = (h - 5) / max(max(self.samples), 1)
        path = QPainterPath(QPointF(0, h - self.samples[0] * scale))
        for i, v in enumerate(self.samples):
            path.lineTo(i * w / (len(self.samples) - 1), h - v * scale)
        p.setPen(QPen(QColor("#55e3cb"), 1.8))
        p.drawPath(path)
        path.lineTo(w, h)
        path.lineTo(0, h)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, QColor(53, 226, 212, 92))
        g.setColorAt(1, QColor(53, 226, 212, 3))
        p.fillPath(path, g)
        p.end()


class TaskItem(QTreeWidgetItem):
    def __lt__(self, other):
        col = self.treeWidget().sortColumn()
        return self.keys[col] < other.keys[col]


class TaskDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(80, 68)

    def paint(self, p, option, index):
        p.save()
        r = option.rect
        p.setClipRect(r)
        selected = option.state & QStyle.State_Selected
        if selected or option.state & QStyle.State_MouseOver:
            p.fillRect(r, QColor("#edf3ff" if selected else "#f6f9ff"))
            if selected and index.column() == 0:
                p.fillRect(r.left(), r.top(), 3, r.height(), QColor(BLUE))
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor("#edf1f7"))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        st = index.data(Qt.UserRole + 1) or ""
        col = index.column()
        value = index.data() or ""
        color = COLORS.get(st, "#62718a")
        x, y, w = r.left() + 10, r.center().y(), r.width() - 20
        font = option.font

        def text(label, left, mid, width, ink="#344359", size=13, bold=False, align=Qt.AlignLeft):
            font.setPixelSize(size)
            font.setWeight(font.Weight.DemiBold if bold else font.Weight.Normal)
            p.setFont(font)
            p.setPen(QColor(ink))
            visible = p.fontMetrics().elidedText(label, Qt.ElideRight, max(1, width))
            p.drawText(QRectF(left, mid - 12, width, 24), align | Qt.AlignVCenter, visible)

        if col == 0:
            kind, ink, tint = file_icon(value)
            p.setBrush(QColor(tint))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(x + 4, y - 17, 34, 34), 9, 9)
            icon(kind, ink).paint(p, x + 11, y - 10, 20, 20)
            text(value, x + 49, y - 10, w - 49, "#192840", 14, True)
            text(index.data(Qt.UserRole + 2) or "", x + 49, y + 11, w - 49, "#667891", 12)
        elif col == 1:
            tint = QColor(color)
            tint.setAlpha(24)
            p.setPen(Qt.NoPen)
            p.setBrush(tint)
            p.drawRoundedRect(QRectF(x, y - 12, min(w, 33 + len(value) * 12), 25), 12, 12)
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(x + 12, y + 1), 3, 3)
            text(value, x + 22, y, w - 22, color, 12, True)
        elif col == 2:
            pct = index.data(Qt.UserRole + 2) or 0
            track = max(8, w - 57)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#e6ebf3"))
            p.drawRoundedRect(QRectF(x, y - 2, track, 6), 3, 3)
            if pct:
                p.setBrush(QColor(color))
                p.drawRoundedRect(QRectF(x, y - 2, max(3, track * pct / 100), 6), 3, 3)
            text(value, x + track, y, 56, "#35445b", 12, True, Qt.AlignRight)
        else:
            text(value, x, y, w, BLUE if col == 4 and st == "active" else "#45556f", 12)
        p.restore()


def source_text(row):
    urls = row.get("urls", [])
    if row.get("status_cache") == "error":
        return (row.get("error") or "下载失败，双击更换链接").splitlines()[0][:180]
    if not urls:
        return row.get("dir", "")
    try:
        parsed = urlsplit(urls[0])
        source = parsed.hostname or parsed.scheme
    except ValueError:
        return "本地任务"
    if len(urls) > 1:
        source += f"   ·   {len(urls)} 个来源"
    if row.get("replace_count"):
        source += f"   ·   换链 {row['replace_count']} 次"
    return source


def empty_art():
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 114">
    <defs><linearGradient id="front" x1="0" y1="0" x2="0" y2="1">
    <stop stop-color="#88adff"/><stop offset="1" stop-color="#4272f8"/></linearGradient></defs>
    <ellipse cx="80" cy="100" rx="54" ry="6" fill="#e8eeff"/>
    <circle cx="80" cy="54" r="52" fill="#f1f5ff"/>
    <path d="M32 43q0-7 7-7h27l9 9h43q8 0 8 8v35q0 9-8 9H40q-8 0-8-8z" fill="#355dd9"/>
    <rect x="55" y="24" width="61" height="65" rx="6" fill="#c2d4ff" transform="rotate(10 85 57)"/>
    <rect x="47" y="18" width="61" height="65" rx="6" fill="#fff" stroke="#cfddff" stroke-width="2" transform="rotate(-7 77 50)"/>
    <path d="M78 29v22m-9-9 9 9 9-9" stroke="#4776fa" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
    <path d="M30 64q-1-6 6-6h87q8 0 7 7l-4 26q-1 7-9 7H41q-8 0-9-7z" fill="url(#front)"/>
    <rect x="67" y="68" width="24" height="5" rx="2.5" fill="#e5efff"/>
    <path d="M18 34h10m-5-5v10m111-10h12m-6-6v12" stroke="#87a8ff" stroke-width="3" stroke-linecap="round"/>
    <circle cx="16" cy="76" r="3" fill="#77dacb"/><circle cx="142" cy="66" r="4" fill="#bdd4ff"/>
    </svg>"""
    pm = QPixmap(320, 228)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    QSvgRenderer(svg).render(painter)
    painter.end()
    pm.setDevicePixelRatio(2)
    return pm


STYLE = """
QWidget {font: 13px "Microsoft YaHei UI"; color:#233451;}
QMainWindow, QWidget#body {background:#f4f6fb;}
QDialog {background:white;}
QFrame#rail {background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #182743, stop:1 #101b31);}
QFrame#panel {background:white; border:1px solid #e2e8f2; border-radius:15px;}
QFrame#meter {background:#213350; border:1px solid #304360; border-radius:13px;}
QLabel {background:transparent;}
QLabel#brand {font:bold 23px "Segoe UI"; color:white;}
QLabel#title {font-size:24px; font-weight:700; color:#142540;}
QLabel#muted, QLabel#unit {color:#63738c; font-size:12px;}
QLabel#section {color:#a5b6d3; font-size:12px;}
QLabel#big {font:600 22px "Segoe UI"; color:#f7faff;}
QLabel#count {font:600 13px "Segoe UI"; color:#3659c2; background:#e1e9ff; border-radius:11px; padding:3px 10px;}
QLabel#empty {font-size:18px; font-weight:bold; color:#243553; padding-top:5px;}
QLabel#dialogTitle {font-size:20px; font-weight:bold; color:#142540;}
QLabel#hint {background:#f1f6ff; color:#536987; padding:12px; border-radius:9px;}
QPushButton {border:1px solid #dce3ef; background:white; color:#30415e; border-radius:8px; padding:8px 13px;}
QPushButton:hover {background:#f1f5ff; border-color:#adc1f1; color:#224dcc;}
QPushButton:pressed {background:#e4edff;}
QPushButton:disabled {color:#97a3b8; background:#f9fbfd; border-color:#edf0f5;}
QPushButton#step {padding:0; font:18px 'Segoe UI';}
QPushButton#tool {padding:6px 10px; border:1px solid transparent;}
QPushButton#tool:disabled {background:transparent; border:1px solid transparent;}
QPushButton#primary, QPushButton#new {background:#305fea; border:0; color:white; font-weight:600; padding:9px 18px;}
QPushButton#new {font-size:14px; border-radius:10px;}
QPushButton#primary:hover,QPushButton#new:hover {background:#214ed3;}
QPushButton#primary:pressed,QPushButton#new:pressed {background:#1f44ae;}
QPushButton#new:disabled {background:#95a9e8;}
QPushButton#nav, QPushButton#settings {text-align:left; border:0; padding:9px 13px; border-radius:9px; color:#d4def2; background:transparent; font-size:14px;}
QPushButton#nav:hover, QPushButton#settings:hover {background:#273b5f;}
QPushButton#nav:checked {color:white; font-weight:600; background:#3566f4;}
QLabel#counter {color:#afc0db; font:600 12px "Segoe UI"; border-radius:8px; padding:0 6px; min-width:12px;}
QTreeWidget {border:none; outline:none; background:white; selection-background-color:#edf3ff;}
QHeaderView {background:#f7f9fc; border:0;}
QHeaderView::section {background:#f7f9fc; color:#62738d; font-size:12px; font-weight:600; padding:10px; border:0; border-bottom:1px solid #eaf0f6;}
QLineEdit,QPlainTextEdit,QSpinBox {border:1px solid #d8e1ee; border-radius:8px; padding:8px 10px; background:#fff; selection-background-color:#305fea;}
QPlainTextEdit:read-only {background:#f6f8fc; color:#64758c;}
QComboBox {border:1px solid #d8e1ee; background:white; border-radius:8px; padding:6px 10px; min-height:22px;}
QComboBox::drop-down {subcontrol-origin:padding; subcontrol-position:top right; width:30px; border:none;}
QComboBox:focus {border-color:#6386ef;}
QComboBox:disabled {background:#f5f7fb; color:#62748e;}
QComboBox QLineEdit {border:0; padding:0; background:transparent;}
QComboBox QAbstractItemView {padding:4px; background:white; border:1px solid #dce3ef; selection-background-color:#305fea;}
QSpinBox {padding:7px 10px; min-height:18px;}
QLineEdit#search {border-radius:10px; padding:7px 9px;}
QLineEdit:focus,QPlainTextEdit:focus,QLineEdit#search:focus,QSpinBox:focus {border-color:#6386ef; background:#fbfcff;}
QCheckBox,QRadioButton {spacing:7px; padding:3px 0;}
QToolButton {color:#305fea; background:transparent; border:0; padding:5px 0;}
QToolButton:hover {color:#183fae;}
QMenu {background:#fff; border:1px solid #e0e6ee; padding:5px;}
QMenu::item {padding:7px 22px; border-radius:4px;}
QMenu::item:selected {background:#eaf0ff; color:#234fce;}
QMenu::separator {height:1px; background:#e6ecf5; margin:4px;}
QTabWidget::pane {border:0; border-top:1px solid #e3e8f2;}
QTabBar::tab {padding:11px 19px; color:#64738b; border-bottom:3px solid transparent;}
QTabBar::tab:selected {color:#305fea; font-weight:bold; border-bottom-color:#305fea;}
QTabBar::tab:hover {background:#f5f8ff;}
QToolTip {background:#172b4b; color:white; border:0; padding:5px;}
QScrollBar:vertical {width:9px; background:#f8faff;}
QScrollBar::handle:vertical {background:#cbd6e8; border-radius:4px; min-height:20px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
"""
