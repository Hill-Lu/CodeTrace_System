"""与应用主题一致的轻量信息提示框。"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
    QPushButton, QVBoxLayout, QWidget,
)


class NoticeDialog(QDialog):
    def __init__(self, message: str, parent: QWidget | None = None, title: str = "提示") -> None:
        super().__init__(parent)
        self.setObjectName("noticeDialog")
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(360)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        card = QFrame()
        card.setObjectName("noticeCard")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer.addWidget(card)

        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(15, 23, 42, 55))
        card.setGraphicsEffect(shadow)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(16)

        header = QHBoxLayout()
        header.setSpacing(8)
        heading = QLabel(title)
        heading.setObjectName("noticeTitle")
        header.addWidget(heading)
        header.addStretch()
        close_button = QPushButton("×")
        close_button.setObjectName("noticeClose")
        close_button.setFixedSize(30, 30)
        close_button.setToolTip("关闭")
        close_button.clicked.connect(self.reject)
        header.addWidget(close_button)
        layout.addLayout(header)

        content = QHBoxLayout()
        content.setSpacing(14)
        info = QLabel("i")
        info.setObjectName("noticeIcon")
        info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        info.setFixedSize(42, 42)
        content.addWidget(info, 0, Qt.AlignmentFlag.AlignTop)
        self.message_label = QLabel(message)
        self.message_label.setObjectName("noticeMessage")
        self.message_label.setWordWrap(True)
        self.message_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content.addWidget(self.message_label, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(content)

        footer = QHBoxLayout()
        footer.addStretch()
        self.ok_button = QPushButton("我知道了")
        self.ok_button.setMinimumWidth(96)
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self.accept)
        footer.addWidget(self.ok_button)
        layout.addLayout(footer)

        self.adjustSize()

