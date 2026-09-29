"""任务进度面板：显示导入和向量化的阶段进度，并提供取消与失败详情入口。

面板只负责展示和发出用户动作，真正的任务逻辑仍由主窗口和 worker 负责。
"""

from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .icons import icon


from app.task_control import TaskCancelled


class ProgressPanel(QWidget):
    """横跨窗口底部的任务进度条。

    - ``cancel_requested``：用户点击取消
    - ``details_requested``：用户查看失败文件详情
    """

    cancel_requested = Signal()
    details_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("progressPanel")
        self._generation = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(9)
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
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("ghostButton")
        self.cancel_button.clicked.connect(lambda: self.cancel_requested.emit())
        row.addWidget(self.cancel_button)
        self.close_button = QPushButton("隐藏")
        self.close_button.setObjectName("ghostButton")
        self.close_button.clicked.connect(self.hide)
        self.close_button.hide()
        row.addWidget(self.close_button)
        layout.addLayout(row)

        self.bar = QProgressBar()
        self.bar.setObjectName("taskBar")
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        layout.addWidget(self.bar)
        self.hide()

    def start(self, title: str, cancellable: bool = True) -> None:
        """开始一个新任务；代数号用于避免旧任务的延迟隐藏影响新任务。"""
        self._generation += 1
        self.title_label.setText(title)
        self.stage_label.setText("准备中…")
        self.bar.setRange(0, 0)
        self.cancel_button.setVisible(cancellable)
        self.cancel_button.setEnabled(True)
        self.details_button.hide()
        self.close_button.hide()
        self.show()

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
        QTimer.singleShot(delay_ms, lambda: self.hide() if generation == self._generation else None)
