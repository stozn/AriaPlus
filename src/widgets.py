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
        p.setPen(QPen(QColor("#dce4f1"), 1, Qt.DotLine))
        for y in (5, h // 2, h):
            p.drawLine(0, y, w, y)
        scale = (h - 5) / max(max(self.samples), 1)
        path = QPainterPath(QPointF(0, h - self.samples[0] * scale))
        for i, v in enumerate(self.samples):
            path.lineTo(i * w / (len(self.samples) - 1), h - v * scale)
        p.setPen(QPen(QColor(BLUE), 1.8))
        p.drawPath(path)
        path.lineTo(w, h)
        path.lineTo(0, h)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, QColor(48, 95, 234, 64))
        g.setColorAt(1, QColor(48, 95, 234, 3))
        p.fillPath(path, g)
        p.end()


class TaskItem(QTreeWidgetItem):
    def __lt__(self, other):
        col = self.treeWidget().sortColumn()
        return self.keys[col] < other.keys[col]


class TaskDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(80, 64)

    def paint(self, p, option, index):
        p.save()
        r = option.rect
        p.setClipRect(r)
        selected = option.state & QStyle.State_Selected
        if selected or option.state & QStyle.State_MouseOver:
            p.fillRect(r, QColor("#ebf1ff" if selected else "#f6f9ff"))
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
            text(value, x + 49, y - 10, w - 49, "#182842", 13, True)
            text(index.data(Qt.UserRole + 2) or "", x + 49, y + 11, w - 49, "#75839a", 11)
        elif col == 1:
            p.setBrush(QColor(color))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(x + 4, y + 1), 3.5, 3.5)
            text(value, x + 15, y, w - 15, color, 12, True)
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


STYLE = """
QWidget {font: 13px "Microsoft YaHei UI"; color: #21314a;}
QMainWindow, QDialog, QWidget#body {background: white;}
QFrame#rail {background:#f4f7fc; border-right:1px solid #e1e7f1;}
QLabel {background:transparent;}
QLabel#brand {font: bold 22px "Segoe UI"; color:#162746;}
QLabel#title {font-size:22px; font-weight:700; color:#162746;}
QLabel#muted {color:#657691; font-size:12px;}
QLabel#section {color:#7a89a2; font-size:12px; font-weight:600;}
QLabel#big {font:600 21px "Segoe UI"; color:#152849;}
QLabel#count {font:600 12px "Segoe UI"; color:#53688e; background:#eaf0fb; border-radius:10px; padding:3px 9px;}
QLabel#empty {font-size:17px; font-weight:bold; color:#314463;}
QFrame#rule {background:#e6ebf4;}
QFrame#notice {background:#fff6e2; border-radius:6px;}
QPushButton {border:1px solid #dce3ef; background:white; color:#30415e; border-radius:7px; padding:7px 12px;}
QPushButton:hover {background:#f3f7ff; border-color:#adc1f1;}
QPushButton:pressed {background:#e6efff;}
QPushButton:disabled {color:#98a6bd; background:#f9fbfd; border-color:#edf0f5;}
QPushButton#primary, QPushButton#new {background:#305fea; border:0; color:white; font-weight:600; padding:9px 17px;}
QPushButton#new {font-size:14px; border-radius:9px;}
QPushButton#primary:hover,QPushButton#new:hover {background:#214ed3;}
QPushButton#nav, QPushButton#settings {text-align:left; border:0; padding:10px 13px; border-radius:8px; color:#445571; background:transparent;}
QPushButton#nav:hover, QPushButton#settings:hover {background:#e9eff9;}
QPushButton#nav:checked {color:#2853d8; font-weight:600; background:#dfe9ff;}
QPushButton#nav QLabel {color:#738199; font:600 12px "Segoe UI";}
QPushButton#nav:checked QLabel {color:#2853d8;}
QTreeWidget {border:none; outline:none; background:white; selection-background-color:#ebf1ff;}
QHeaderView {background:#f6f8fc; border:0;}
QHeaderView::section {background:#f6f8fc; color:#61718a; font-size:12px; font-weight:600; padding:10px; border:0; border-bottom:1px solid #e5eaf3;}
QSpinBox { min-height: 30px; padding-left: 6px; }
QLineEdit,QPlainTextEdit {border:1px solid #d9e1ee; border-radius:7px; padding:6px 8px; background:#fff; selection-background-color:#305fea;}
QLineEdit#search {background:#f6f8fc; border:1px solid #e9eef7; border-radius:9px; padding:7px 9px;}
QLineEdit:focus,QPlainTextEdit:focus,QLineEdit#search:focus {border-color:#6284ee;}
QMenu {background:#fff; border:1px solid #e0e6ee; padding:5px;}
QMenu::item {padding:7px 22px; border-radius:4px;}
QMenu::item:selected {background:#eaf0ff; color:#234fce;}
QMenu::separator {height:1px; background:#e6ecf5; margin:4px;}
QTabWidget::pane {border:0; border-top:1px solid #dde5f1;}
QTabBar::tab {padding:10px 18px; color:#63728b; border-bottom:2px solid transparent;}
QTabBar::tab:selected {color:#305fea; font-weight:bold; border-bottom-color:#305fea;}
QToolTip {background:#172b4b; color:white; border:0; padding:5px;}
QScrollBar:vertical {width:9px; background:#f8faff;}
QScrollBar::handle:vertical {background:#cbd6e8; border-radius:4px; min-height:20px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
"""
