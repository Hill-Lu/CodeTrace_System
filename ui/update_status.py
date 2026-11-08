"""状态栏的更新状态入口。

检查更新是异步任务：点击后必须立刻有反馈，结果返回后再用同一处文字
告知“最新 / 可更新 / 失败”。这里只负责展示和一个 ``clicked`` 信号，
真正的检查、下载与重启流程仍由 ``ui.update_manager`` 负责。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QSizePolicy, QWidget

from .icons import icon
from .theme import current_colors


class UpdateStatusChip(QWidget):
    """状态栏右侧的更新状态条。

    - 检查中：不确定进度条 + “正在检查更新…”（不显示虚构百分比）
    - 已是最新：“当前已是最新版本”
    - 发现新版本：可点击，打开更新说明
    - 检查失败：可点击重试，详细原因放在悬停提示里
    """

    clicked = Signal()

    # 状态到图标的映射：图标只做辅助，文字始终说明当前结果。
    ICONS = {"checking": "refresh", "latest": "check", "available": "bolt",
             "error": "refresh", "ignored": "check", "ready": "check"}

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("updateChip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setAccessibleName("更新状态")
        # 状态栏会把可扩展控件撑满，因此宽度固定为文字宽度，避免挤占状态信息。
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 8, 0)
        layout.setSpacing(6)
        self.bar = QProgressBar(self)
        self.bar.setObjectName("updateChipBar")
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedSize(48, 6)
        self.bar.hide()
        layout.addWidget(self.bar)
        self.icon_label = QLabel(self)
        self.icon_label.setObjectName("updateChipIcon")
        self.icon_label.setFixedSize(14, 14)
        layout.addWidget(self.icon_label)
        self.label = QLabel("", self)
        self.label.setObjectName("updateChipText")
        layout.addWidget(self.label)

        self._state = "idle"
        self._actionable = False
        self._detail = ""
        self._dots = 0
        self._timer = QTimer(self)
        self._timer.setInterval(450)
        self._timer.timeout.connect(self._tick)
        self._apply_state()
        self.hide()

    # ------------------------------------------------------------------ 查询
    @property
    def state(self) -> str:
        return self._state

    @property
    def actionable(self) -> bool:
        return self._actionable

    def message(self) -> str:
        """当前显示文字，便于界面自验与测试。"""
        return self.label.text()

    # ------------------------------------------------------------------ 状态
    def set_checking(self, message: str = "正在检查更新") -> None:
        self._state, self._actionable = "checking", False
        self._detail = message
        self._dots = 0
        # 预留三个点的宽度，动画时状态栏不跟着左右抖动。
        self.label.setMinimumWidth(self.label.fontMetrics().horizontalAdvance(message + "..."))
        self.bar.show()
        self._timer.start()
        self._render()
        self.show()

    def set_latest(self, version: str) -> None:
        self._finish()
        self._state, self._actionable = "latest", False
        self._detail = "点击可重新检查更新"
        self._set_text(f"当前已是最新版本 {version}")
        self.show()

    def set_available(self, version: str) -> None:
        self._finish()
        self._state, self._actionable = "available", True
        self._detail = "点击查看更新说明并决定是否更新"
        self._set_text(f"发现新版本 {version}，可更新")
        self.show()

    def set_error(self, detail: str = "", retryable: bool = True) -> None:
        self._finish()
        self._state, self._actionable = "error", retryable
        self._detail = f"检查更新失败：{detail}" if detail else "检查更新失败"
        self._set_text("检查更新失败，点击重试" if retryable else "检查更新失败")
        self.show()

    def set_ignored(self, version: str) -> None:
        self._finish()
        self._state, self._actionable = "ignored", False
        self._detail = "可在“帮助 → 检查更新”中重新查看此版本"
        self._set_text(f"已忽略新版本 {version}")
        self.show()

    def set_ready(self, version: str) -> None:
        """下载与校验已完成，只等当前业务任务结束后重启。"""
        self._finish()
        self._state, self._actionable = "ready", False
        self._detail = "关闭并重新打开后即使用新版本；当前任务会正常结束"
        self._set_text(f"更新 {version} 已准备好，等待重启")
        self.show()

    def reset(self) -> None:
        self._finish()
        self._state, self._actionable, self._detail = "idle", False, ""
        self.label.setText("")
        self.setToolTip("")
        self._apply_state()
        self.hide()

    # ------------------------------------------------------------------ 内部
    def _finish(self) -> None:
        self._timer.stop()
        self.bar.hide()

    def _set_text(self, text: str) -> None:
        self.label.setMinimumWidth(0)
        self.label.setText(text)
        self.setToolTip(self._detail)
        self.setAccessibleName(text or "更新状态")
        self._apply_state()
        self.adjustSize()

    def _apply_state(self) -> None:
        self.setProperty("state", self._state)
        self.style().unpolish(self)
        self.style().polish(self)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._actionable
                       else Qt.CursorShape.ArrowCursor)
        colors = current_colors()
        # 文字颜色直接按当前主题计算：祖先控件动态属性变化不会自动重绘子控件，
        # 用后代选择器会在“失败 → 可更新”切换后残留上一种颜色。
        color, weight = colors["muted"], 400
        if self._state == "available":
            color, weight = colors["accent_hover"], 600
        elif self._state == "error":
            color = colors["error"]
        self.label.setStyleSheet(f"color: {color}; font-weight: {weight};")
        name = self.ICONS.get(self._state)
        if name:
            icon_color = colors["muted" if self._state in ("checking", "ignored") else "accent"]
            self.icon_label.setPixmap(icon(name, icon_color, 14).pixmap(14, 14))
        else:
            self.icon_label.clear()

    def _render(self) -> None:
        self.label.setText(f"{self._detail}{'.' * (self._dots + 1)}")
        self.setToolTip("正在连接更新站点，请稍候；期间界面仍可正常使用。")
        self._apply_state()

    def _tick(self) -> None:
        self._dots = (self._dots + 1) % 3
        self._render()

    def refresh_theme(self) -> None:
        """主题切换后按当前强调色重绘（由 apply_application_theme 调用）。"""
        self._apply_state()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._actionable:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)
