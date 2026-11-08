"""独立更新程序的阶段窗口。

主窗口退出到新版就绪之间存在空档：下载已完成，但等待退出、校验、切换
版本和启动新版都需要时间。这个窗口由 CodeTraceUpdater.exe 单独显示，
不依赖主程序是否还在运行，因此空档期不会出现“什么都没有”的界面。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

# 阶段键与用户可见文案；键由 tools/updater.py 的 perform() 逐步上报。
STAGE_TEXT = {
    "preparing": "准备更新…",
    "waiting": "等待 CodeTrace 正常退出…",
    "verifying": "校验更新文件…",
    "switching": "切换版本…",
    "starting": "正在启动新版…",
    "done": "更新完成，正在启动 CodeTrace…",
}


def _window_icon():
    try:
        from .application_icon import application_icon
        return application_icon()
    except Exception:
        # 辅助程序可能没有随包携带图标资源，缺少时不影响更新流程。
        return None


class UpdateProgressWindow(QWidget):
    """显示更新阶段的置顶小窗口。

    更新进行中不接受手动关闭，避免用户误关后既没有主程序也没有结果提示；
    失败后显示原因并放开关闭按钮。
    """

    def __init__(self, version: str = "", previous: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("CodeTrace 更新")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setFixedWidth(460)
        icon = _window_icon()
        if icon is not None:
            self.setWindowIcon(icon)
        self._finished = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)

        self.title_label = QLabel("正在更新 CodeTrace", self)
        font = self.title_label.font()
        font.setPointSize(max(font.pointSize() + 2, 11))
        font.setBold(True)
        self.title_label.setFont(font)
        layout.addWidget(self.title_label)

        self.stage_label = QLabel(STAGE_TEXT["preparing"], self)
        self.stage_label.setObjectName("updateStage")
        self.stage_label.setWordWrap(True)
        stage_font = self.stage_label.font()
        stage_font.setPointSize(max(stage_font.pointSize() + 1, 10))
        self.stage_label.setFont(stage_font)
        layout.addWidget(self.stage_label)

        self.bar = QProgressBar(self)
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        layout.addWidget(self.bar)

        detail = f"{previous} → {version}" if previous and version else ""
        self.detail_label = QLabel(detail, self)
        self.detail_label.setObjectName("updateDetail")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail_label)

        self.hint_label = QLabel("更新期间请勿关闭此窗口，完成后 CodeTrace 会自动启动。", self)
        self.hint_label.setObjectName("updateHint")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.error_label = QLabel("", self)
        self.error_label.setObjectName("updateError")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("font-weight: 600;")
        self.error_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        self.close_button = QPushButton("关闭", self)
        self.close_button.clicked.connect(self.close)
        self.close_button.hide()
        layout.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignRight)
        self.adjustSize()

    # ------------------------------------------------------------------ 阶段
    def set_stage(self, key: str, detail: str = "") -> None:
        self.stage_label.setText(STAGE_TEXT.get(key, key))
        if detail:
            self.detail_label.setText(detail)

    def set_version(self, previous: str, version: str) -> None:
        if previous and version:
            self.detail_label.setText(f"{previous} → {version}")

    def succeed(self) -> None:
        self._finished = True
        self.set_stage("done")
        self.bar.setRange(0, 1)
        self.bar.setValue(1)
        self.hint_label.hide()
        QTimer.singleShot(1200, self.close)

    def fail(self, message: str) -> None:
        self._finished = True
        self.title_label.setText("CodeTrace 更新未完成")
        self.stage_label.setText("更新未完成，现有程序不受影响。")
        self.error_label.setText(message)
        self.error_label.show()
        self.bar.hide()
        self.hint_label.hide()
        self.close_button.show()
        self.adjustSize()

    @property
    def finished(self) -> bool:
        return self._finished

    def closeEvent(self, event) -> None:
        if not self._finished:
            event.ignore()
            return
        super().closeEvent(event)
