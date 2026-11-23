"""界面图标：用 QPainter 直接绘制矢量小图标。

不依赖 emoji 或第三方图标库，颜色和尺寸都跟随主题，因此在任何 Windows
环境下渲染结果一致。设计网格为 24x24，线条风格统一。
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from .theme import current_colors


def _pixmap(name: str, color: str, size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.4, size * 0.095))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    scale = size / 24.0

    def point(x: float, y: float) -> QPointF:
        return QPointF(x * scale, y * scale)

    if name == "folder":
        painter.drawRoundedRect(_rect(painter, 3, 8, 18, 12, scale), 2 * scale, 2 * scale)
        painter.drawRoundedRect(_rect(painter, 3, 5, 8, 5, scale), 1.5 * scale, 1.5 * scale)
    elif name in {"tree_expand_all", "tree_collapse_all"}:
        painter.drawRoundedRect(_rect(painter, 2, 9, 11, 9, scale), scale, scale)
        painter.drawPolyline([point(2, 9), point(2, 6), point(7, 6), point(9, 9)])
        direction = 1 if name == "tree_expand_all" else -1
        for y in (8, 15):
            painter.drawPolyline([point(16, y - direction * 2),
                                  point(19.5, y + direction * 2),
                                  point(23, y - direction * 2)])
    elif name == "file":
        path = QPainterPath(point(6, 3))
        path.lineTo(point(15, 3))
        path.lineTo(point(19, 7))
        path.lineTo(point(19, 21))
        path.lineTo(point(6, 21))
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(point(15, 3), point(15, 7))
        painter.drawLine(point(15, 7), point(19, 7))
    elif name == "archive":
        painter.drawRoundedRect(_rect(painter, 4, 4, 16, 16, scale), 2.5 * scale, 2.5 * scale)
        painter.drawLine(point(12, 4), point(12, 9))
        painter.drawLine(point(9.5, 12), point(14.5, 12))
        painter.drawLine(point(9.5, 15.5), point(14.5, 15.5))
    elif name == "refresh":
        painter.drawArc(_rect(painter, 4.5, 4.5, 15, 15, scale), 60 * 16, 250 * 16)
        path = QPainterPath(point(18.5, 8.5))
        path.lineTo(point(18.5, 3.5))
        path.lineTo(point(13.5, 5.5))
        painter.drawPath(path)
    elif name == "history":
        painter.drawArc(_rect(painter, 4, 4, 16, 16, scale), 135 * 16, -315 * 16)
        painter.drawPolyline([point(3, 4), point(3, 9), point(8, 9)])
        painter.drawPolyline([point(12, 7), point(12, 12), point(15.5, 14)])
    elif name == "bolt":
        path = QPainterPath(point(13.5, 2.5))
        for x, y in ((6.5, 13.5), (11, 13.5), (10.5, 21.5), (17.5, 10.5), (13, 10.5)):
            path.lineTo(point(x, y))
        path.closeSubpath()
        painter.setBrush(QColor(color))
        painter.drawPath(path)
    elif name == "search":
        painter.drawEllipse(point(10.5, 10.5), 6 * scale, 6 * scale)
        painter.drawLine(point(15, 15), point(20.5, 20.5))
    elif name == "chat":
        painter.drawRoundedRect(_rect(painter, 3, 4.5, 18, 12.5, scale), 3 * scale, 3 * scale)
        path = QPainterPath(point(8, 17))
        path.lineTo(point(8, 21.5))
        path.lineTo(point(12.5, 17))
        painter.drawPath(path)
    elif name == "robot":
        painter.drawRoundedRect(_rect(painter, 4, 6, 16, 14, scale), 3 * scale, 3 * scale)
        painter.drawLine(point(12, 6), point(12, 3.5))
        painter.drawEllipse(point(12, 2.7), 0.9 * scale, 0.9 * scale)
        painter.drawEllipse(point(9, 12), 1.1 * scale, 1.1 * scale)
        painter.drawEllipse(point(15, 12), 1.1 * scale, 1.1 * scale)
        painter.drawLine(point(9, 16), point(15, 16))
    elif name == "copy":
        painter.drawRoundedRect(_rect(painter, 9, 9, 11, 11, scale), scale, scale)
        painter.drawPolyline([point(6, 16), point(4, 16), point(4, 4), point(16, 4), point(16, 6)])
    elif name == "plus":
        painter.drawLine(point(5, 12), point(19, 12))
        painter.drawLine(point(12, 5), point(12, 19))
    elif name == "trash":
        painter.drawLine(point(3.5, 6.5), point(20.5, 6.5))
        painter.drawPolyline([point(9, 6.5), point(9, 4), point(15, 4), point(15, 6.5)])
        painter.drawRoundedRect(_rect(painter, 6, 6.5, 12, 13.5, scale), 2.5 * scale, 2.5 * scale)
        painter.drawLine(point(10, 10), point(10, 16.5))
        painter.drawLine(point(14, 10), point(14, 16.5))
    elif name == "close":
        painter.drawLine(point(6.5, 6.5), point(17.5, 17.5))
        painter.drawLine(point(17.5, 6.5), point(6.5, 17.5))
    elif name == "stop":
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(_rect(painter, 6, 6, 12, 12, scale), 2.5 * scale, 2.5 * scale)
    elif name == "check":
        painter.drawPolyline([point(5, 12.5), point(10, 17.5), point(19, 7)])
    elif name == "sparkle":
        path = QPainterPath(point(12, 3))
        path.lineTo(point(14.2, 9.8))
        path.lineTo(point(21, 12))
        path.lineTo(point(14.2, 14.2))
        path.lineTo(point(12, 21))
        path.lineTo(point(9.8, 14.2))
        path.lineTo(point(3, 12))
        path.lineTo(point(9.8, 9.8))
        path.closeSubpath()
        painter.setBrush(QColor(color))
        painter.drawPath(path)
    elif name in {
        "panel_project_open", "panel_project_closed",
        "panel_code_open", "panel_code_closed",
        "panel_chat_open", "panel_chat_closed",
    }:
        painter.drawRoundedRect(_rect(painter, 2.5, 4, 19, 16, scale), 2 * scale, 2 * scale)
        if name.startswith("panel_project"):
            if name.endswith("_open"):
                painter.drawLine(point(9, 5), point(9, 19))
                painter.drawLine(point(5, 8), point(7, 8))
                painter.drawLine(point(5, 12), point(7, 12))
                painter.drawLine(point(5, 16), point(7, 16))
            else:
                painter.drawPolyline([point(6, 9), point(9, 12), point(6, 15)])
        elif name.startswith("panel_code"):
            if name.endswith("_open"):
                painter.drawLine(point(4, 14), point(20, 14))
                painter.drawLine(point(8, 8), point(16, 8))
                painter.drawLine(point(8, 11), point(16, 11))
            else:
                painter.drawPolyline([point(9, 12), point(12, 15), point(15, 12)])
        else:
            if name.endswith("_open"):
                painter.drawLine(point(15, 5), point(15, 19))
                painter.drawLine(point(5, 8), point(12, 8))
                painter.drawLine(point(5, 12), point(12, 12))
                painter.drawLine(point(5, 16), point(12, 16))
            else:
                painter.drawPolyline([point(15, 9), point(18, 12), point(15, 15)])
    elif name == "layers":
        painter.drawPolyline([point(12, 3), point(20.5, 7.5), point(12, 12), point(3.5, 7.5), point(12, 3)])
        painter.drawPolyline([point(3.5, 12), point(12, 16.5), point(20.5, 12)])
        painter.drawPolyline([point(3.5, 16.5), point(12, 21), point(20.5, 16.5)])
    painter.end()
    return pixmap


def _rect(painter: QPainter, x: float, y: float, width: float, height: float, scale: float):
    from PySide6.QtCore import QRectF

    return QRectF(x * scale, y * scale, width * scale, height * scale)


class _ThemedIconEngine(QIconEngine):
    def __init__(self, name, color):
        super().__init__()
        self.name, self.color = name, color

    def clone(self):
        return _ThemedIconEngine(self.name, self.color)

    def pixmap(self, size, mode, state):
        colors = current_colors()
        role = {"#FFFFFF": "on_accent", "#46566E": "muted", "#475569": "muted",
                "#2563EB": "accent"}.get(self.color.upper())
        return _pixmap(self.name, colors[role] if role else self.color, min(size.width(), size.height()))

    def paint(self, painter, rect, mode, state):
        painter.drawPixmap(rect, self.pixmap(rect.size(), mode, state))


def icon(name: str, color: str = "#475569", size: int = 16) -> QIcon:
    """按名称生成图标；未知名称返回空图标而不抛异常。"""
    return QIcon(_ThemedIconEngine(name, color))


FILE_ICON_COLORS = {
    ".py": "#3776AB", ".java": "#E76F00", ".js": "#D6A700", ".jsx": "#61DAFB",
    ".ts": "#3178C6", ".tsx": "#3178C6", ".json": "#2E9E5B", ".yaml": "#CB171E",
    ".yml": "#CB171E", ".md": "#64748B", ".c": "#5C6BC0", ".h": "#5C6BC0",
    ".cpp": "#00599C", ".hpp": "#00599C", ".cs": "#68217A", ".go": "#00ADD8",
    ".rs": "#CE422B", ".kt": "#7F52FF", ".kts": "#7F52FF",
}


def file_icon(path_or_name: str, size: int = 16) -> QIcon:
    """返回按扩展名配色的文件图标。"""
    from pathlib import Path

    suffix = Path(path_or_name).suffix.lower()
    return icon("file", FILE_ICON_COLORS.get(suffix, "#64748B"), size)


def logo_pixmap(size: int = 40, start: str = "#2563EB", end: str = "#7C3AED") -> QPixmap:
    """应用徽标：渐变圆角方块 + 白色代码括号。"""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor(start))
    gradient.setColorAt(1.0, QColor(end))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(0, 0, size, size, size * 0.28, size * 0.28)

    pen = QPen(QColor("#FFFFFF"))
    pen.setWidthF(max(1.6, size * 0.085))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    scale = size / 24.0
    painter.drawPolyline([
        QPointF(9.5 * scale, 7.5 * scale),
        QPointF(5 * scale, 12 * scale),
        QPointF(9.5 * scale, 16.5 * scale),
    ])
    painter.drawPolyline([
        QPointF(14.5 * scale, 7.5 * scale),
        QPointF(19 * scale, 12 * scale),
        QPointF(14.5 * scale, 16.5 * scale),
    ])
    painter.end()
    return pixmap
