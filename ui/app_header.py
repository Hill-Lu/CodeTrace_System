"""顶部品牌区：应用徽标、标题、分段式面板开关和项目徽章。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .icons import logo_pixmap
from .theme import current_colors


PANEL_LABELS = (("项目", 0), ("代码", 1), ("问答", 2))


class AppHeader(QWidget):
    """顶部卡片；面板开关的状态变化通过 ``panel_toggled`` 抛出。"""

    panel_toggled = Signal(int, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("appHeader")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(14)

        logo = QLabel()
        logo.setObjectName("appLogo")
        logo.setPixmap(logo_pixmap(42))
        logo.setFixedSize(42, 42)
        layout.addWidget(logo)

        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(2)
        title = QLabel("代码语义检索工作台")
        title.setObjectName("pageTitle")
        subtitle = QLabel("AST 分块 · Embedding 向量化 · FAISS 检索 · 可追溯问答")
        subtitle.setObjectName("mutedLabel")
        texts.addWidget(title)
        texts.addWidget(subtitle)
        layout.addLayout(texts)
        layout.addStretch()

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

        self.project_label = QLabel("未打开项目")
        self.project_label.setObjectName("projectBadge")
        layout.addWidget(self.project_label)

    def set_project(self, text: str) -> None:
        self.project_label.setText(text or "未打开项目")

    def refresh_theme(self):
        colors = current_colors()
        self.findChild(QLabel, "appLogo").setPixmap(logo_pixmap(42, colors["accent"], colors["accent_hover"]))
