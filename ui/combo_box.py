"""圆角下拉框：显式绘制箭头，避免原生样式与 QSS 混用时箭头消失。"""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox

from .theme import current_colors


class RoundedComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = current_colors()
        pen = QPen(QColor(colors["text"] if self.isEnabled() else colors["muted"]))
        pen.setWidthF(1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        center_x = self.width() - 12
        center_y = self.height() / 2
        painter.drawPolyline([
            QPointF(center_x - 3.5, center_y - 1.5),
            QPointF(center_x, center_y + 2),
            QPointF(center_x + 3.5, center_y - 1.5),
        ])
        painter.end()
