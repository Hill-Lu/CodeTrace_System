"""菜单栏右侧的紧凑工作区工具条。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)



PANEL_LABELS = (("项目", 0), ("代码", 1), ("问答", 2))


class AppHeader(QWidget):
    """顶部卡片；面板开关的状态变化通过 ``panel_toggled`` 抛出。"""

    panel_toggled = Signal(int, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspaceToolbar")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 6, 2)
        layout.setSpacing(6)

        segment = QFrame()
        segment.setObjectName("panelSegment")
        segment_layout = QHBoxLayout(segment)
        segment_layout.setContentsMargins(3, 3, 3, 3)
        segment_layout.setSpacing(3)
        self.panel_buttons: list[QPushButton] = []
        for label, index in PANEL_LABELS:
            button = QPushButton(label)
            button.setObjectName("panelToggle")
            button.setCheckable(True)
            button.setChecked(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.toggled.connect(lambda checked, i=index: self.panel_toggled.emit(i, checked))
            self.panel_buttons.append(button)
            segment_layout.addWidget(button)
        layout.addWidget(segment)

        self.project_label = QLabel("未打开项目 · v—")
        self._project_text = "未打开项目 · v—"
        self.project_label.setObjectName("projectBadge")
        self.project_label.setMinimumWidth(120)
        self.project_label.setMaximumWidth(300)
        self.project_label.setFixedHeight(30)
        self.project_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.project_label.setToolTip("未打开项目 · v—")
        layout.addWidget(self.project_label)

    def set_project(self, text: str) -> None:
        value = text or "未打开项目 · v—"
        self._project_text = value
        self._refresh_project_label()
        self.project_label.setToolTip(value)

    def _refresh_project_label(self) -> None:
        self.project_label.setText(self.project_label.fontMetrics().elidedText(
            self._project_text, Qt.TextElideMode.ElideMiddle,
            max(80, self.project_label.width() - 24),
        ))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._refresh_project_label()

    def refresh_theme(self):
        self.update()
