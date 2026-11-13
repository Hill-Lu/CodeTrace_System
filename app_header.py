"""菜单栏右侧的紧凑工作区工具条。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from .icons import icon


PANEL_LABELS = (("项目文件区", 0), ("代码块区", 1), ("问答区", 2))
PANEL_ICONS = {
    0: ("panel_project_open", "panel_project_closed"),
    1: ("panel_code_open", "panel_code_closed"),
    2: ("panel_chat_open", "panel_chat_closed"),
}


class AppHeader(QWidget):
    """顶部面板开关；状态变化通过 panel_toggled 信号抛出。"""

    panel_toggled = Signal(int, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspaceToolbar")
        self.setFixedHeight(28)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 6, 0)
        layout.setSpacing(5)

        segment = QFrame()
        segment.setObjectName("panelSegment")
        segment_layout = QHBoxLayout(segment)
        segment_layout.setContentsMargins(0, 0, 0, 0)
        segment_layout.setSpacing(2)
        self.panel_buttons: list[QPushButton] = []
        for label, index in PANEL_LABELS:
            button = QPushButton()
            button.setObjectName("panelToggle")
            button.setCheckable(True)
            button.setChecked(True)
            button.setFixedSize(26, 26)
            button.setIconSize(QSize(18, 18))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAccessibleName(f"{label}开关")
            button.toggled.connect(
                lambda checked, b=button, i=index: self._panel_button_toggled(i, b, checked)
            )
            self.panel_buttons.append(button)
            segment_layout.addWidget(button)
            self._set_panel_button_state(index, button, True, label)
        layout.addWidget(segment)

        self.project_label = QLabel("未打开项目 · v—")
        self._project_text = "未打开项目 · v—"
        self.project_label.setObjectName("projectBadge")
        self.project_label.setMinimumWidth(96)
        self.project_label.setMaximumWidth(220)
        self.project_label.setFixedHeight(26)
        self.project_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.project_label.setAccessibleName("当前项目与版本")
        self.project_label.setToolTip(self._project_text)
        layout.addWidget(self.project_label)

    def _set_panel_button_state(
        self, index: int, button: QPushButton, visible: bool, label: str | None = None
    ) -> None:
        label = label or PANEL_LABELS[index][0]
        open_icon, closed_icon = PANEL_ICONS[index]
        button.setIcon(icon(open_icon if visible else closed_icon,
                            "#2563EB" if visible else "#475569"))
        button.setToolTip(f"{'隐藏' if visible else '显示'}{label}")
        button.setAccessibleDescription(
            f"当前已展开{label}；激活后收起" if visible else f"当前已收起{label}；激活后展开"
        )

    def _panel_button_toggled(self, index: int, button: QPushButton, visible: bool) -> None:
        self._set_panel_button_state(index, button, visible)
        self.panel_toggled.emit(index, visible)

    def set_panel_state(self, index: int, visible: bool) -> None:
        button = self.panel_buttons[index]
        if button.isChecked() != visible:
            was_blocked = button.blockSignals(True)
            button.setChecked(visible)
            button.blockSignals(was_blocked)
        self._set_panel_button_state(index, button, visible)

    def set_project(self, text: str) -> None:
        value = text or "未打开项目 · v—"
        self._project_text = value
        self._refresh_project_label()
        self.project_label.setToolTip(value)

    def _refresh_project_label(self) -> None:
        self.project_label.setText(self.project_label.fontMetrics().elidedText(
            self._project_text, Qt.TextElideMode.ElideMiddle,
            max(40, self.project_label.width() - 18),
        ))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._refresh_project_label()

    def refresh_theme(self):
        for label, index in PANEL_LABELS:
            self._set_panel_button_state(
                index, self.panel_buttons[index], self.panel_buttons[index].isChecked(), label
            )
        self.update()