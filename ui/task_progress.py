"""任务进度面板：显示导入和向量化的阶段进度，并提供取消与失败详情入口。

面板只负责展示和发出用户动作，真正的任务逻辑仍由主窗口和 worker 负责。
"""

from __future__ import annotations

from PySide6.QtCore import QTimer, Signal, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .icons import icon


from app.runtime.task_control import TaskCancelled


class ProgressPanel(QWidget):
    """横跨窗口底部的任务进度条。

    - ``cancel_requested``：用户点击取消
    - ``details_requested``：用户查看失败文件详情
    """

    cancel_requested = Signal()
    details_requested = Signal()
    collapse_requested = Signal()
    expand_requested = Signal()
    resized = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("progressPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # QSS supplies the theme colour; auto-fill prevents the parent
        # content panes from showing through while the panel is raised.
        self.setAutoFillBackground(True)
        self._generation = 0
        self._expanded = True
        self._height = 112

        # The former thin handle is now a full-width themed header.  The
        # complete header remains draggable, while the body owns the task
        # status and progress controls below it.
        self.progress_header = _ProgressDragHandle(self)
        self.progress_header.delta_changed.connect(self._drag_height)
        self.drag_handle = self.progress_header  # backwards-compatible alias

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.progress_header)

        body = QWidget(self)
        body.setObjectName("progressBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(12, 10, 12, 8)
        body_layout.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(7)
        badge = QLabel()
        badge.setPixmap(icon("bolt", "#2563EB", 15).pixmap(15, 15))
        badge.setProperty("themeIcon", "bolt")
        badge.setFixedSize(15, 15)
        row.addWidget(badge)
        self.title_label = QLabel("")
        self.title_label.setObjectName("progressTitle")
        row.addWidget(self.title_label)
        self.stage_label = QLabel("")
        self.stage_label.setObjectName("mutedLabel")
        row.addWidget(self.stage_label, 1)
        self.details_button = QPushButton("查看失败文件")
        self.details_button.setObjectName("ghostButton")
        self.details_button.clicked.connect(lambda: self.details_requested.emit())
        self.details_button.hide()
        row.addWidget(self.details_button)
        self.cancel_button = QPushButton("取消任务")
        self.cancel_button.setObjectName("ghostButton")
        self.cancel_button.clicked.connect(lambda: self.cancel_requested.emit())
        row.addWidget(self.cancel_button)
        self.close_button = QToolButton()
        self.close_button.setParent(self.progress_header)
        self.close_button.setText("―")
        self.close_button.setToolTip("收起进度面板")
        self.close_button.setObjectName("progressCollapseButton")
        self.close_button.setCursor(Qt.CursorShape.ArrowCursor)
        self.close_button.clicked.connect(self.collapse)
        body_layout.addLayout(row)

        self.bar = QProgressBar()
        self.bar.setObjectName("taskBar")
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        body_layout.addWidget(self.bar)
        # Consume any extra panel height after the progress group so the
        # status row and bar stay anchored near the top while resizing.
        body_layout.addStretch(1)
        layout.addWidget(body, 1)
        self.hide()

    def resizeEvent(self, event):
        # Keep the collapse affordance in the panel's upper-right dead corner
        # and independent from the status-row layout.
        header_width = self.progress_header.width()
        self.close_button.setGeometry(max(0, header_width - 48), 3, 38, 22)
        self.close_button.raise_()
        super().resizeEvent(event)

    def _drag_height(self, delta: int) -> None:
        self._height = max(64, self._height - int(delta))
        self.resized.emit(self._height)

    def set_expanded(self, expanded: bool) -> None:
        if expanded:
            self.expand()
        else:
            self.collapse()

    def is_expanded(self) -> bool:
        return self._expanded and self.isVisible()

    def expand(self) -> None:
        self._expanded = True
        self.show()
        self.raise_()
        self.expand_requested.emit()

    def collapse(self) -> None:
        self._expanded = False
        self.hide()
        self.collapse_requested.emit()

    def start(self, title: str, cancellable: bool = True) -> None:
        """开始一个新任务；代数号用于避免旧任务的延迟隐藏影响新任务。"""
        self._generation += 1
        self.title_label.setText(title)
        self.stage_label.setText("准备中…")
        self.bar.setRange(0, 0)
        self.cancel_button.setVisible(cancellable)
        self.cancel_button.setEnabled(True)
        self.details_button.hide()
        self.close_button.show()
        self.expand()

    def update_progress(self, stage: str, current: int, total: int) -> None:
        if total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(min(current, total))
            self.stage_label.setText(f"{stage}：{current}/{total}")
        else:
            self.bar.setRange(0, 0)
            self.stage_label.setText(f"{stage}：已处理 {current} 个文件")

    def finish(self, message: str, failed_count: int = 0) -> None:
        """任务结束；有失败文件时保留面板，等待用户查看详情。"""
        self.bar.setRange(0, 1)
        self.bar.setValue(1)
        self.stage_label.setText(message)
        self.cancel_button.hide()
        self.close_button.show()
        if failed_count:
            self.details_button.setText(f"查看失败文件（{failed_count}）")
            self.details_button.show()
            self.show()
        else:
            self.details_button.hide()
            self._schedule_hide()

    def cancel_done(self, message: str) -> None:
        self.title_label.setText("任务已取消")
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.stage_label.setText(message)
        self.cancel_button.hide()
        self.details_button.hide()
        self.close_button.show()
        self._schedule_hide()

    def fail(self, message: str) -> None:
        self.title_label.setText("任务失败")
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.stage_label.setText(message)
        self.cancel_button.hide()
        self.details_button.hide()
        self.close_button.show()

    def _schedule_hide(self, delay_ms: int = 4000) -> None:
        generation = self._generation
        QTimer.singleShot(delay_ms, lambda: self.collapse() if generation == self._generation else None)


class _ProgressDragHandle(QFrame):
    """浮层顶部的垂直拖拽把手。"""

    delta_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("progressHeader")
        self.setFixedHeight(28)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self._last_y = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._last_y = event.globalPosition().toPoint().y()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._last_y is not None:
            current = event.globalPosition().toPoint().y()
            self.delta_changed.emit(current - self._last_y)
            self._last_y = current
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._last_y = None
        super().mouseReleaseEvent(event)


class ProgressPeek(QPushButton):
    """浮层收起后保留在左下角的实时进度入口。"""

    clicked_to_expand = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("progressPeek")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setText("⚡ 就绪")
        self.clicked.connect(self.clicked_to_expand.emit)
        self.hide()

    def update_progress(self, text: str) -> None:
        self.setText(f"⚡ {text}")
        self.show()
