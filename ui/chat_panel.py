"""代码问答面板：气泡消息、Markdown 回答渲染和可点击的证据卡片。

本模块只负责界面表现，不访问数据库、不调用网络接口。检索、问答和源码定位
由主窗口通过信号连接完成，因此该组件可以单独渲染和测试。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal, QEvent, QPoint
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QDialog,
    QMenu,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QSizePolicy,
    QTextBrowser,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .answer_statistics import AnswerStatisticsCard
from .icons import icon
from .combo_box import RoundedComboBox
from .theme import ACCENT, current_colors, set_tone


ASK_BUTTON_TEXT = "回答并引用"
STOP_BUTTON_TEXT = "停止回答"
STOPPING_BUTTON_TEXT = "正在停止…"


def _local_datetime(value: Any) -> datetime | None:
    """把保存下来的 ISO 时间转换为本地时间。

    数据库写入的是带时区的 UTC 时间；没有时区的旧值按本地时间解释，避免重复
    换算把时间整体推移几个小时。无法解析时返回 None，由调用方决定回退展示。
    """
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    return stamp if stamp.tzinfo is None else stamp.astimezone()


def format_question_time(created_at: Any, now: datetime | None = None) -> str:
    """按“同年省略年份、跨年补全年份”的格式展示提问发送时间。"""
    stamp = _local_datetime(created_at)
    if stamp is None:
        return ""
    reference = now.astimezone() if isinstance(now, datetime) else datetime.now().astimezone()
    if stamp.year == reference.year:
        return stamp.strftime("%m月%d日 %H:%M")
    return stamp.strftime("%Y年%m月%d日 %H:%M")

class _EvidenceToggle(QPushButton):
    """保留单行按钮样式，窄窗口只省略尾部，完整信息保留在悬停提示中。"""
    def __init__(self, text, tooltip):
        super().__init__(text)
        self._full_text = text
        self.setObjectName("evidenceToggle")
        self.setToolTip(tooltip)
        self.setAccessibleName(text)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setCheckable(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight,
                                                   max(1, self.width() - 32)))


class _SessionButton(QPushButton):
    """Show a tooltip even when a session icon is hovered in an inactive window."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setToolTip(name)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)
        self._tooltip_timer = QTimer(self)
        self._tooltip_timer.setSingleShot(True)
        self._tooltip_timer.setInterval(400)
        self._tooltip_timer.timeout.connect(self._show_tip)

    def _show_tip(self) -> None:
        menu = self.menu()
        if self.isVisible() and (menu is None or not menu.isVisible()):
            QToolTip.showText(self.mapToGlobal(QPoint(0, self.height() + 4)),
                              self.toolTip(), self, self.rect())

    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().enterEvent(event)
        self._tooltip_timer.start()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self._cancel_tip()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self._cancel_tip()
        super().mousePressEvent(event)

    def _cancel_tip(self) -> None:
        self._tooltip_timer.stop()
        if QToolTip.text() == self.toolTip():
            QToolTip.hideText()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            return True  # The hover timer owns the tooltip.
        return super().event(event)


class _ChatModelLabel(QLabel):
    """显示模型名，按输入区剩余宽度截断。"""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("chatModelLabel")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.set_model("")

    def set_model(self, name: str) -> None:
        self._model_text = f"模型：{name}" if name else "未配置模型"
        self.setToolTip(self._model_text)
        self.setAccessibleName(self._model_text)
        self._update_text()

    def _update_text(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._model_text, Qt.TextElideMode.ElideRight,
                                                  self.contentsRect().width()))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._update_text()


class _MarkdownView(QTextBrowser):
    """只读、按内容自动撑高、不抢滚轮的 Markdown 视图。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setOpenExternalLinks(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._markdown = ""
        self.document().setDocumentMargin(0)
        self.refresh_theme()
        self.document().contentsChanged.connect(self._sync_height)

    def refresh_theme(self):
        colors = current_colors()
        self.setStyleSheet(f"background: {colors['surface']}; color: {colors['text']}; border: none; padding: 0px;")
        self.document().setDefaultStyleSheet(
            f"pre, code {{ white-space: pre-wrap; background: {colors['raised']}; }}"
            f"a {{ color: {colors['accent']}; }}"
            "pre { padding: 6px; }"
            "p { margin: 0 0 6px 0; }"
            "ul, ol { margin: 0 0 6px 0; }"
            "h1, h2, h3, h4 { margin: 6px 0 4px 0; }"
        )
        self.setMarkdown(self._markdown)
        self._sync_height()

    def set_markdown(self, text: str) -> None:
        self._markdown = text
        self.setMarkdown(text)
        self._sync_height()

    def _sync_height(self) -> None:
        width = self.viewport().width()
        if width <= 0:
            width = max(self.width(), 160)
        self.document().setTextWidth(width)
        height = int(self.document().size().height()) + 2
        if height != self.height():
            self.setFixedHeight(max(height, 20))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._sync_height()

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt API name
        # 让滚轮继续传递给外层对话滚动区。
        event.ignore()


class _QuestionInput(QPlainTextEdit):
    """Enter 提交问题，Ctrl+Enter 换行。"""

    submitted = Signal()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API name
        is_enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if is_enter and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if not self.isReadOnly():
                self.insertPlainText("\n")
            event.accept()
            return
        if is_enter and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            if not event.isAutoRepeat():
                self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class UserBubble(QFrame):
    """用户消息及气泡下方的操作栏。"""

    delete_requested = Signal(object)

    def __init__(self, text: str, created_at: Any = None, parent: QWidget | None = None,
                 *, message_id: str | None = None, readonly: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("chatUserMessage")
        self._text = text
        self.message_id = message_id
        self.readonly = readonly
        self.created_at = created_at or datetime.now().astimezone().isoformat()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.bubble = QFrame()
        self.bubble.setObjectName("chatBubbleUser")
        body = QVBoxLayout(self.bubble)
        body.setContentsMargins(12, 9, 12, 9)
        self.label = QLabel(text)
        self.label.setObjectName("chatBubbleUserText")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.addWidget(self.label)
        layout.addWidget(self.bubble, 0, Qt.AlignmentFlag.AlignRight)

        self.meta = QWidget()
        self.meta.setObjectName("chatUserMeta")
        policy = self.meta.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.meta.setSizePolicy(policy)
        actions = QHBoxLayout(self.meta)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(5)
        self.time_label = QLabel(format_question_time(self.created_at))
        self.time_label.setObjectName("chatUserTime")
        self.time_label.setToolTip("提问发送时间（本地时间）")
        actions.addWidget(self.time_label)
        self.copy_button = self._action("copy", "复制提问")
        self.copy_button.clicked.connect(self.copy_text)
        actions.addWidget(self.copy_button)
        self.delete_button = self._action("trash", "删除提问")
        self.delete_button.clicked.connect(lambda: self.delete_requested.emit(self))
        self.delete_button.setVisible(not readonly)
        actions.addWidget(self.delete_button)
        layout.addWidget(self.meta, 0, Qt.AlignmentFlag.AlignRight)
        self.meta.hide()
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._hide_meta_if_outside)
        self.bubble.installEventFilter(self)
        self.meta.installEventFilter(self)

    def _action(self, name: str, label: str) -> QPushButton:
        button = QPushButton()
        button.setObjectName("chatUserAction")
        button.setProperty("chatActionIcon", name)
        button.setFixedSize(23, 23)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(label)
        button.setAccessibleName(label)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setIcon(icon(name, current_colors()["muted"], 15))
        return button

    def refresh_theme(self) -> None:
        for button in (self.copy_button, self.delete_button):
            button.setIcon(icon(button.property("chatActionIcon"), current_colors()["muted"], 15))

    def preferred_width(self, maximum: int) -> int:
        metrics = self.label.fontMetrics()
        lines = self._text.splitlines() or [""]
        width = max(metrics.horizontalAdvance(line.expandtabs(4)) for line in lines)
        margins = self.bubble.layout().contentsMargins()
        return max(48, min(maximum, width + margins.left() + margins.right() + 2))

    def eventFilter(self, watched, event):
        if watched in (self.bubble, self.meta):
            if event.type() == QEvent.Type.Enter:
                self._hover_timer.stop()
                self.meta.show()
            elif event.type() == QEvent.Type.Leave:
                self._hover_timer.start(160)
        return super().eventFilter(watched, event)

    def _hide_meta_if_outside(self) -> None:
        if not any(widget.rect().contains(widget.mapFromGlobal(QCursor.pos()))
                   for widget in (self.bubble, self.meta)):
            self.meta.hide()

    def copy_text(self) -> None:
        QApplication.clipboard().setText(self._text)


class AssistantBubble(QFrame):
    """回答气泡，左对齐、白底边框，正文按 Markdown 渲染。"""

    def __init__(self, markdown: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatBubbleAssistant")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(12, 10, 12, 10)
        self._layout.setSpacing(6)
        self.body = _MarkdownView()
        self.body.set_markdown(markdown)
        self._layout.addWidget(self.body)

    def set_level(self, level: str, reason: str, average_score: float | None) -> None:
        """在回答下方追加证据可信度徽标和说明。"""
        text = f"证据可信度：{level}"
        if average_score is not None:
            text += f" · 平均相似度 {average_score:.4f}"
        badge = QLabel(text)
        badge.setWordWrap(True)
        badge.setObjectName("confidenceBadge")
        set_tone(badge, {"高": "success", "中": "warning", "低": "error"}.get(level, "muted"))
        if reason:
            badge.setToolTip(reason)
        self._layout.addWidget(badge)
        if reason:
            note = QLabel(reason)
            note.setObjectName("mutedLabel")
            note.setWordWrap(True)
            self._layout.addWidget(note)

    def set_analysis_note(self, text: str) -> None:
        note = QLabel(text)
        note.setObjectName("chatAnalysisNote")
        note.setWordWrap(True)
        self._layout.addWidget(note)

    def set_reliability(self, level: str, reason: str, score: float | None) -> None:
        """历史回放时展示保存下来的回答可靠度，措辞与实时回答保持一致。"""
        text = f"回答可靠度：{level}"
        if score is not None:
            text += f" · 评分 {float(score):.2f}"
        badge = QLabel(text)
        badge.setWordWrap(True)
        badge.setObjectName("confidenceBadge")
        set_tone(badge, {"高": "success", "中": "warning", "低": "error"}.get(level, "muted"))
        if reason:
            badge.setToolTip(reason)
        self._layout.addWidget(badge)

    def set_notice(self, text: str, tone: str = "info") -> None:
        self.body.hide()
        self._notice_label = SystemNote(text, tone)
        self._notice_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._layout.addWidget(self._notice_label)
        if tone in {"error", "warning"}:
            self.setProperty("noticeTone", tone)
            self.style().unpolish(self)
            self.style().polish(self)


class ProgressBubble(QFrame):
    """生成中的占位气泡，带圆形加载动画。"""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatBubbleAssistant")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        self.spinner = _Spinner()
        layout.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignTop)
        self.label = QLabel(text)
        self.label.setObjectName("chatBubbleAssistantText")
        self.label.setWordWrap(True)
        layout.addWidget(self.label, 1, Qt.AlignmentFlag.AlignTop)

    def preferred_width(self, maximum: int) -> int:
        """等待提示保持紧凑，并在窄窗口中自动收缩。"""
        margins = self.layout().contentsMargins()
        text_width = self.label.fontMetrics().horizontalAdvance(self.label.text())
        # 不设置最小气泡宽度：短阶段提示也应立即收缩。
        natural = (text_width + margins.left() + margins.right() + self.spinner.width()
                   + self.layout().spacing() + 2 * self.frameWidth() + 2)
        return min(maximum, natural)


class _Spinner(QWidget):
    """跟随当前主题颜色旋转的轻量圆形指示器。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("busySpinner")
        self.setFixedSize(20, 20)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._advance)
        self._timer.start()

    def _advance(self) -> None:
        self._angle = (self._angle - 18) % 360
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        circle = self.rect().adjusted(3, 3, -3, -3)
        colors = current_colors()
        track = QPen(QColor(colors["border"]), 2.5)
        track.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(track)
        painter.drawEllipse(circle)
        arc = QPen(QColor(colors["accent"]), 2.5)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc)
        painter.drawArc(circle, self._angle * 16, 105 * 16)


class SystemNote(QLabel):
    """居中的说明文字，用于欢迎语、检索小结和错误提示。"""

    def __init__(self, text: str, tone: str = "muted", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("chatSystemNoteError" if tone == "error" else "chatSystemNote")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)


class WelcomeCard(QFrame):
    """无对话时展示的紧凑功能欢迎卡。"""


    def __init__(self, parent: QWidget | None = None, *, project_ready: bool = True,
                 message: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("chatWelcomeCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 22, 18, 18)
        layout.setSpacing(9)
        self.avatar = QLabel()
        self.avatar.setObjectName("chatWelcomeIcon")
        self.avatar.setFixedSize(46, 46)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.refresh_theme()
        layout.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignHCenter)
        title = QLabel("你好，我可以帮你理解代码" if project_ready else "准备好后，开始理解代码")
        title.setWordWrap(True)
        title.setObjectName("chatWelcomeTitle")
        title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        intro = QLabel(message or ("检索代码结构、分析调用关系，并用可追溯证据回答问题。" if project_ready
                                   else "先在中间打开项目，再按下面的步骤准备代码问答。"))
        intro.setObjectName("mutedLabel")
        intro.setWordWrap(True)
        intro.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(intro)
        items = (("代码检索与调用链分析", "Bug 定位与实现逻辑解释", "引用证据与源码定位") if project_ready
                 else ("1  导入项目，浏览源码", "2  配置模型，生成向量", "3  提问，并查看引用证据"))
        for text in items:
            item = QLabel(text)
            item.setObjectName("chatWelcomeItem")
            item.setWordWrap(True)
            row = QHBoxLayout()
            row.setSpacing(6)
            if project_ready:
                marker = QLabel()
                marker.setProperty("themeIcon", "check")
                marker.setPixmap(icon("check", current_colors()["accent"], 15).pixmap(15, 15))
                row.addWidget(marker, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(item, 1)
            layout.addLayout(row)

    def refresh_theme(self) -> None:
        self.avatar.setPixmap(icon("robot", current_colors()["accent"], 28).pixmap(28, 28))


class EvidenceCard(QFrame):
    """可点击的证据卡片，点击后定位到对应源码行。"""

    activated = Signal(dict)

    def __init__(self, item: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("evidenceCard")
        self.payload = dict(item)
        path = item.get("path", "")
        start_line = item.get("start_line", 0)
        end_line = item.get("end_line", 0)
        score = float(item.get("final_score", item.get("score", 0.0)) or 0.0)
        vector_score = item.get("vector_score", item.get("score"))
        ai_score = item.get("ai_score")

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        unavailable = item.get("unavailable_reason", "")
        tooltip = unavailable or f"点击定位到 {path}:{start_line}-{end_line}"
        reason = item.get("reason", "")
        if reason:
            tooltip += f"\n证据支持依据：{reason}"
        if item.get("relevance") is not None:
            tooltip += ("\n相关性 {relevance:.0%} · 直接支持 {direct_support:.0%} · "
                        "完整性 {completeness:.0%} · 结构一致性 {structural_consistency:.0%}").format(**item)
        self.setToolTip(tooltip)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(5)

        head = QHBoxLayout()
        head.setSpacing(7)
        badge = QLabel(f"[{item.get('number', '?')}]")
        badge.setObjectName("evidenceBadge")
        head.addWidget(badge)
        symbol = QLabel(item.get("symbol") or "未命名")
        symbol.setObjectName("evidenceSymbol")
        symbol.setWordWrap(True)
        symbol.setMinimumWidth(0)
        head.addWidget(symbol, 1)
        if item.get("historical"):
            score_label = QLabel("历史引用 · 点击定位源码")
        elif ai_score is not None:
            score_label = QLabel(f"可信度 {score:.2f} · AI {float(ai_score):.2f} · 向量 {float(vector_score or 0):.2f}")
        elif item.get("evidence_role") in {"direct", "supporting", "context", "irrelevant"}:
            roles = {"direct": "直接证据", "supporting": "辅助证据", "context": "上下文", "irrelevant": "低相关"}
            score_label = QLabel(f"{roles[item['evidence_role']]} · 支持度 {score:.2f}")
        else:
            score_label = QLabel(f"相似度 {score:.4f}")
        score_label.setObjectName("evidenceScore")
        score_label.setWordWrap(True)
        score_label.setMinimumWidth(0)
        score_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(score_label)
        layout.addLayout(head)

        location = QLabel(path if unavailable else f"{path}:{start_line}-{end_line}")
        location.setObjectName("evidencePath")
        location.setWordWrap(True)
        layout.addWidget(location)

        bar = QProgressBar()
        bar.setObjectName("evidenceBar")
        bar.setRange(0, 100)
        bar.setValue(max(0, min(100, int(round(score * 100)))))
        bar.setTextVisible(False)
        bar.setFixedHeight(5)
        layout.addWidget(bar)
        if reason:
            rationale = QLabel(reason)
            rationale.setObjectName("mutedLabel")
            rationale.setWordWrap(True)
            layout.addWidget(rationale)
        points = item.get("evidence_points") or []
        if points:
            detail = QLabel("依据：" + "；".join(str(point) for point in points[:3]))
            detail.setWordWrap(True)
            detail.setObjectName("mutedLabel")
            layout.addWidget(detail)
        if item.get("limitations"):
            limitation = QLabel("局限：" + str(item["limitations"]))
            limitation.setWordWrap(True)
            limitation.setObjectName("mutedLabel")
            layout.addWidget(limitation)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit(self.payload)
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activated.emit(self.payload)
            return
        super().keyPressEvent(event)


class ChatPanel(QWidget):
    """问答区组件：气泡消息流 + 输入区 + 证据卡片。

    对外只暴露信号和几个渲染方法，主窗口不需要了解内部控件结构：

    - ``ask_requested`` / ``clear_requested`` / ``stop_requested``：用户动作；
      “回答并引用”在生成期间原位变成“停止回答”，同一个按钮先发
      ``ask_requested``、生成中再发 ``stop_requested``。
    - ``evidence_activated``：点击证据卡片，携带 chunk 定位信息
    """

    ask_requested = Signal()
    clear_requested = Signal()
    new_conversation_requested = Signal()
    message_delete_requested = Signal(object)
    stop_requested = Signal()
    evidence_activated = Signal(dict)
    conversation_activated = Signal(str, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatPanel")
        # ChatPanel 继承 QWidget，需要显式启用样式背景，主题中的外边框
        # 才会像左侧 QFrame 面板一样稳定绘制。
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._rows: list[QWidget] = []
        self._sized_widgets: list[QWidget] = []
        self._busy_row: QWidget | None = None
        self._welcome: WelcomeCard | None = None
        self._active_turn: UserBubble | None = None
        self._project_ready = False
        self._actions_busy = False
        self._follow_latest = True
        self._scroll_request_pending = False
        self._setting_scroll = False
        self._stream_bubble: AssistantBubble | None = None
        self._stream_label: QLabel | None = None
        self._stream_parts: list[str] = []
        self._stream_timer = QTimer(self)
        self._stream_timer.setSingleShot(True)
        self._stream_timer.setInterval(40)
        self._stream_timer.timeout.connect(self._flush_stream)
        self._answering = False

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(7)
        badge = QLabel()
        badge.setObjectName("sectionIcon")
        badge.setPixmap(icon("chat", ACCENT, 15).pixmap(15, 15))
        badge.setProperty("themeIcon", "chat")
        badge.setFixedSize(15, 15)
        header.addWidget(badge)
        title = QLabel("代码问答")
        title.setObjectName("sectionTitle")
        header.addWidget(title)
        hint = QLabel("回答只依据当前版本检索到的代码块")
        hint.setObjectName("mutedLabel")
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(hint, 1)
        self._header_hint = hint
        self.history_button = self._session_button("history", "历史会话")
        self.history_button.setMenu(QMenu(self.history_button))
        self.clear_button = self._session_button("trash", "清空对话")
        self.clear_button.clicked.connect(self.clear_requested.emit)
        self.new_button = self._session_button("plus", "新建会话")
        self.new_button.clicked.connect(self.new_conversation_requested.emit)
        for button in (self.history_button, self.clear_button, self.new_button):
            header.addWidget(button)
        self.set_conversations([], None)
        root.addLayout(header)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("chatScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.verticalScrollBar().rangeChanged.connect(self._on_scroll_range_changed)
        self.scroll.verticalScrollBar().actionTriggered.connect(self._on_user_scroll_action)
        self.scroll.verticalScrollBar().sliderPressed.connect(self._pause_following)
        self.scroll.verticalScrollBar().sliderReleased.connect(self._resume_if_at_bottom)
        self.scroll.viewport().installEventFilter(self)
        self.feed = QWidget()
        self.feed.setObjectName("chatFeed")
        self.feed_layout = QVBoxLayout(self.feed)
        self.feed_layout.setContentsMargins(2, 2, 2, 2)
        self.feed_layout.setSpacing(9)
        self.feed_layout.addStretch(1)
        self.scroll.setWidget(self.feed)
        self.messages = QStackedWidget()
        self.messages.addWidget(self.scroll)
        self.welcome_scroll = QScrollArea()
        self.welcome_scroll.setObjectName("chatWelcomeScroll")
        self.welcome_scroll.setWidgetResizable(True)
        self.welcome_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.welcome_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        welcome_page = QWidget()
        welcome_page.setObjectName("chatWelcomePage")
        self.welcome_layout = QVBoxLayout(welcome_page)
        self.welcome_layout.setContentsMargins(12, 8, 12, 8)
        self.welcome_layout.addStretch()
        self.welcome_layout.addStretch()
        self.welcome_scroll.setWidget(welcome_page)
        self.welcome_scroll.viewport().installEventFilter(self)
        self.messages.addWidget(self.welcome_scroll)
        root.addWidget(self.messages, 1)

        self.composer = QFrame()
        self.composer.setObjectName("questionComposer")
        composer_layout = QVBoxLayout(self.composer)
        composer_layout.setContentsMargins(5, 3, 6, 6)
        composer_layout.setSpacing(2)
        self.input = _QuestionInput()
        self.input.setObjectName("questionInput")
        self.input.setPlaceholderText("例如：这个项目的用户登录流程在哪里实现？")
        self.input.setFixedHeight(88)
        self.input.submitted.connect(lambda: self.ask_requested.emit())
        composer_layout.addWidget(self.input)

        actions = QHBoxLayout()
        actions.setContentsMargins(5, 0, 0, 0)
        actions.setSpacing(6)
        self.model_label = _ChatModelLabel()
        actions.addWidget(self.model_label, 1)
        self.mode_selector = RoundedComboBox()
        self.mode_selector.setObjectName("analysisModeSelector")
        self.mode_selector.addItem("标准分析", "standard")
        self.mode_selector.addItem("深入分析", "deep")
        self.mode_selector.setToolTip("标准适合定位和单一方法；深入适合调用链、架构和跨文件问题")
        actions.addWidget(self.mode_selector)
        # 问答只有一个主按钮：空闲时提交问题，生成中在原位置变成“停止回答”。
        self.ask_button = QPushButton(ASK_BUTTON_TEXT)
        self.ask_button.setObjectName("chatAskButton")
        self.ask_button.setProperty("role", "ask")
        self.ask_button.setIcon(icon("chat", "#FFFFFF", 15))
        self.ask_button.setToolTip("检索当前版本代码并生成带引用的回答")
        self.ask_button.clicked.connect(self._on_ask_clicked)
        actions.addWidget(self.ask_button)
        composer_layout.addLayout(actions)
        root.addWidget(self.composer)

    @staticmethod
    def _session_button(symbol: str, name: str) -> QPushButton:
        button = _SessionButton(name)
        button.setObjectName("chatSessionButton")
        button.setFixedSize(32, 32)
        button.setAccessibleName(name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setProperty("sessionIcon", symbol)
        button.setIcon(icon(symbol, current_colors()["muted"], 16))
        return button

    def refresh_theme(self) -> None:
        for button in (self.history_button, self.clear_button, self.new_button):
            button.setIcon(icon(button.property("sessionIcon"), current_colors()["muted"], 16))

    def set_chat_model(self, name: str) -> None:
        self.model_label.set_model(name)

    # ---------------------------------------------------------------- 输入区

    def question_text(self) -> str:
        return self.input.toPlainText().strip()

    def analysis_mode(self) -> str:
        return self.mode_selector.currentData() or "standard"

    def update_stage(self, text: str) -> None:
        text = text.lstrip("①②③④⑤⑥ ")
        if self._busy_row is not None:
            bubble = self._busy_row.findChild(ProgressBubble)
            if bubble is not None:
                bubble.label.setText(text)
                self._apply_widths()
        # 回答文本流结束后还要核验覆盖度并整理最终引用。此时旧的进度气泡
        # 已被回答气泡替换，因此需要同步更新回答底部的阶段提示。
        if self._stream_label is not None and text.startswith("核验"):
            self._stream_label.setText("正在生成证据…")
            self._scroll_to_bottom()

    def add_reliability(self, result: dict | None, stats: dict, mode: str,
                        evidence: list | None = None) -> None:
        """只在完成结构化核验后显示程序计算的可靠度。"""
        bubbles = self.findChildren(AssistantBubble)
        host = bubbles[-1] if bubbles else None
        if mode == "no_code_evidence":
            if host is not None:
                host.set_analysis_note("代码证据相关性：低 · 本次为普通 AI 回答，未使用源码证据，不进行代码可靠度评分。")
            return
        if result is None:
            if host is not None:
                host.set_analysis_note("回答可靠度：待核验。" if mode != "vector_fallback"
                                       else "证据评估不可用；按向量相关性排序，不显示回答可靠度。")
            return
        # 每张可靠度卡片只持有本条回答的证据，避免跳转到后来回答的源码。
        evidence_by_number = {item["number"]: dict(item) for item in (evidence or [])}
        card = QFrame()
        card.setObjectName("reliabilityCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        def label(text, target=layout, name="", muted=False):
            widget = QLabel(text)
            widget.setTextFormat(Qt.TextFormat.PlainText)
            widget.setWordWrap(True)
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            widget.setObjectName(name or ("mutedLabel" if muted else ""))
            target.addWidget(widget)
            return widget
        title = label(f"回答可靠度  {round(result['score'] * 100)} / 100 · {result['level']}", name="sectionTitle")
        title.setToolTip("根据当前证据支持度、问题覆盖度、可追溯性和引用核验计算")
        score_bar = QProgressBar()
        score_bar.setRange(0, 100)
        score_bar.setValue(round(result["score"] * 100))
        score_bar.setTextVisible(False)
        score_bar.setFixedHeight(5)
        score_bar.setObjectName("reliabilityBar")
        layout.addWidget(score_bar)
        aspects = result["aspects"]
        states = [("covered", "已解答", ""), ("partial", "部分解答", ""),
                  ("not_verifiable", "解答状态无法判定", ""), ("missing", "未解答", "")]
        def answer_status(item):
            return item.get("answer_status", item["status"])
        counts = {state: sum(answer_status(item) == state for item in aspects) for state, _, _ in states}
        label(f"共 {len(aspects)} 个问题要点 · 已解答 {counts['covered']} 个 · 部分解答 {counts['partial']} 个\n"
              f"无法判定 {counts['not_verifiable']} 个 · 未解答 {counts['missing']} 个", name="coverageSummary")
        label("解答状态表示回答是否解释了该要点；证据是否充分另行标注，已解答不等于已证实。", muted=True)
        for state, state_name, mark in states:
            group = [(index, item) for index, item in enumerate(aspects, 1) if answer_status(item) == state]
            if not group:
                continue
            heading = label(f"{state_name} · {len(group)} 项", name="sectionTitle")
            set_tone(heading, {"covered": "success", "partial": "warning", "missing": "error", "not_verifiable": "muted"}[state])
            for index, item in group:
                section = QFrame()
                section.setObjectName("coverageItem")
                inner = QVBoxLayout(section)
                inner.setContentsMargins(10, 9, 10, 9)
                inner.setSpacing(5)
                label(f"要点 {index} · {item['text']}", inner)
                references = [evidence_by_number[n] for n in item.get("supporting_evidence", []) if n in evidence_by_number]
                if references:
                    links = QLabel(" ".join(f'<a href="{entry["number"]}">[{entry["number"]}]</a>' for entry in references))
                    links.setWordWrap(True)
                    links.setObjectName("evidenceLinks")
                    links.setToolTip("点击编号查看证据详情")
                    links.linkActivated.connect(lambda number, entries=evidence_by_number:
                        self._show_evidence_details(entries[int(number)]))
                    inner.addWidget(links)
                if item.get("evidence_warning"):
                    label("证据说明：" + item["evidence_warning"], inner, muted=True)
                if state != "covered":
                    label("待补充：" + (item.get("missing_reason") or "该要点尚未完整解答，需要进一步分析。"), inner, muted=True)
                elif not references:
                    label("本要点没有可定位的引用，尚不能确认源码依据。", inner, muted=True)
                layout.addWidget(section)
        details_button = QPushButton("展开评分组成与核验结果")
        details_button.setObjectName("ghostButton")
        details_button.setCheckable(True)
        details = QWidget()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        for name, key, weight in (("证据支持度", "evidence_support", 40), ("有证据支持的解答比例", "coverage_score", 35),
                                  ("结论可追溯性", "grounded_claim_ratio", 15), ("引用准确性", "citation_accuracy", 10)):
            label(f"{name}：{result[key]:.0%} · 权重 {weight}%", details_layout, muted=True)
        label(f"冲突扣分：{result['contradiction_penalty'] * 100:.0f} 分", details_layout, muted=True)
        for conflict in result.get("contradictions", []):
            label("冲突：" + str(conflict), details_layout, muted=True)
        details.hide()
        details_button.toggled.connect(details.setVisible)
        details_button.toggled.connect(lambda checked: details_button.setText("收起评分组成与核验结果" if checked else "展开评分组成与核验结果"))
        layout.addWidget(details_button)
        layout.addWidget(details)
        label("可靠度反映本次源码证据的支持程度，不是答案正确的概率。", muted=True)
        if host is not None:
            host._layout.addWidget(card)
        else:
            self._add_row(card, False)

    def clear_question(self) -> None:
        self.input.clear()

    def set_busy(self, busy: bool, message: str = "") -> None:
        """回答生成中把主按钮原位切换为“停止回答”，结束后恢复原状态。"""
        self._apply_busy(bool(busy), False, bool(busy), message or "正在生成回答…")

    def set_task_state(self, kind, state, busy):
        """按任务状态更新问答区；回答任务使用原位停止，其他任务禁用入口。"""
        answering = bool(busy) and kind == "answer"
        stopping = answering and state in {"stopping", "exiting"}
        self._apply_busy(
            answering, stopping, bool(busy),
            "正在检索代码…" if kind == "search" else "正在检索代码并生成回答…")

    def _apply_busy(self, answering: bool, stopping: bool, busy: bool, message: str) -> None:
        was_answering = self._answering
        self._answering = answering
        if answering:
            # 同一个按钮：生成中变成“停止回答”，停止中显示进度并禁用。
            self.ask_button.setText(STOPPING_BUTTON_TEXT if stopping else STOP_BUTTON_TEXT)
            self.ask_button.setIcon(icon("stop", current_colors()["error"], 15))
            self.ask_button.setToolTip("停止当前回答：已显示片段保留，但不写入历史")
            self._set_ask_role("stop")
            self.ask_button.setEnabled(not stopping)
        else:
            self.ask_button.setText(ASK_BUTTON_TEXT)
            self.ask_button.setIcon(icon("chat", "#FFFFFF", 15))
            self.ask_button.setToolTip("检索当前版本代码并生成带引用的回答")
            self._set_ask_role("ask")
            self.ask_button.setEnabled(not busy)
        self._actions_busy = busy
        self.clear_button.setEnabled(not busy)
        self.new_button.setEnabled(not busy)
        for widget in self._sized_widgets:
            if isinstance(widget, UserBubble):
                widget.delete_button.setEnabled(not busy)
        self.history_button.setEnabled(not busy)
        self.input.setReadOnly(busy)
        if answering and not was_answering:
            if self._busy_row is None:
                self._busy_row = self._add_row(ProgressBubble(message), False)
        elif not answering and was_answering:
            if self._busy_row is not None:
                self._remove_row(self._busy_row)
                self._busy_row = None

    def _on_ask_clicked(self) -> None:
        if self._answering:
            self.stop_requested.emit()
        else:
            self.ask_requested.emit()

    def _set_ask_role(self, role: str) -> None:
        if self.ask_button.property("role") == role:
            return
        self.ask_button.setProperty("role", role)
        self.ask_button.style().unpolish(self.ask_button)
        self.ask_button.style().polish(self.ask_button)

    # ---------------------------------------------------------------- 消息流

    def append_stream(self, text: str) -> None:
        if not text:
            return
        if self._stream_bubble is None:
            if self._busy_row is not None:
                self._remove_row(self._busy_row)
                self._busy_row = None
            self._stream_bubble = AssistantBubble("")
            self._stream_label = QLabel("正在生成回答…")
            self._stream_label.setObjectName("mutedLabel")
            self._stream_label.setWordWrap(True)
            self._stream_bubble._layout.addWidget(self._stream_label)
            self._add_row(self._stream_bubble, False)
        self._stream_parts.append(text)
        # 合并快速到达的片段，避免每个 token 都重新排版整个 Markdown。
        if not self._stream_timer.isActive():
            self._stream_timer.start()

    def _flush_stream(self) -> None:
        self._stream_timer.stop()
        if self._stream_bubble is not None:
            self._stream_bubble.body.set_markdown("".join(self._stream_parts))
            self._scroll_to_bottom()

    def finish_stream(self, text: str, level: str | None, reason: str, score: float | None,
                      analysis_note: str = "", *, reliability: dict | None = None) -> None:
        self._stream_timer.stop()
        # 结束后追加评分和证据只更新内容，保留用户当前阅读位置。
        self._follow_latest = False
        if self._stream_bubble is None:
            self.add_assistant(text, level, reason, score, analysis_note, reliability)
        else:
            self._stream_bubble.body.set_markdown(text)
            if level:
                self._stream_bubble.set_level(level, reason, score)
            if reliability:
                self._stream_bubble.set_reliability(reliability["level"], reliability["reason"], reliability["score"])
            if analysis_note:
                self._stream_bubble.set_analysis_note(analysis_note)
            self._stream_label.hide()
        self._reset_stream()
        self._scroll_to_bottom()

    def fail_stream(self, message: str) -> None:
        self._flush_stream()
        if self._stream_label is not None:
            self._stream_label.setText(f"未保存 · {message}")
            self._stream_label.setObjectName("chatSystemNoteError")
            self._stream_label.style().unpolish(self._stream_label)
            self._stream_label.style().polish(self._stream_label)
        else:
            self.add_note(f"问答失败，未保存：{message}", tone="error")
        self._reset_stream()

    def stop_stream(self) -> None:
        """保留已显示片段，用普通提示色标记用户主动停止。"""
        self._flush_stream()
        if self._stream_label is not None:
            self._stream_label.setText("已停止，未保存")
            self._stream_label.setObjectName("chatSystemNote")
            self._stream_label.style().unpolish(self._stream_label)
            self._stream_label.style().polish(self._stream_label)
        else:
            self.add_note("已停止，未保存")
        self._reset_stream()

    def _reset_stream(self) -> None:
        self._stream_timer.stop()
        self._stream_bubble = None
        self._stream_label = None
        self._stream_parts = []

    def reset_hint(self, text: str, *, project_ready: bool = True) -> None:
        self._clear_feed()
        self._project_ready = project_ready
        if self._welcome is not None:
            self.welcome_layout.removeWidget(self._welcome)
            self._welcome.hide()
            self._welcome.deleteLater()
        self._welcome = WelcomeCard(project_ready=project_ready, message=text)
        self.welcome_layout.insertWidget(1, self._welcome, 0, Qt.AlignmentFlag.AlignHCenter)
        self.messages.setCurrentWidget(self.welcome_scroll)
        self._fit_welcome()

    def _fit_welcome(self) -> None:
        if self._welcome is None:
            return
        margins = self.welcome_layout.contentsMargins()
        available = self.welcome_scroll.viewport().width() - margins.left() - margins.right()
        self._welcome.setFixedWidth(max(1, min(390, available)))

    @staticmethod
    def _conversation_label(entry: dict, current: bool) -> str:
        stamp = str(entry.get("updated_at") or entry.get("created_at") or "")[:16].replace("T", " ")
        preview = " ".join(str(entry.get("preview") or "（没有提问记录）").split())
        if len(preview) > 26:
            preview = preview[:26] + "…"
        marker = "● " if current else ""
        return f"{marker}{stamp} · {int(entry.get('message_count') or 0)} 条 · {preview}"

    def set_conversations(self, conversations: list[dict], current_id: str | None,
                          unlinked: list[dict] | None = None) -> None:
        """刷新历史会话入口；条目由数据层提供，问答区不直接访问数据库。"""
        menu = self.history_button.menu()
        menu.clear()
        for entry in conversations:
            conversation_id = str(entry.get("conversation_id"))
            menu.addAction(
                self._conversation_label(entry, conversation_id == current_id),
                lambda _checked=False, value=conversation_id: self.conversation_activated.emit(value, False))
        if not conversations:
            empty = menu.addAction("当前版本还没有历史问答")
            empty.setEnabled(False)
        if unlinked:
            menu.addSeparator()
            heading = menu.addAction("未关联版本的旧记录（仅供查看）")
            heading.setEnabled(False)
            for entry in unlinked:
                conversation_id = str(entry.get("conversation_id"))
                menu.addAction(
                    self._conversation_label(entry, False),
                    lambda _checked=False, value=conversation_id: self.conversation_activated.emit(value, True))
        self.history_button.setEnabled(not self._actions_busy)

    @staticmethod
    def _history_evidence_items(evidences: list[dict]) -> list[dict]:
        """把数据层的历史引用整理成证据卡片数据；关联失效时保留卡片并说明原因。"""
        items = []
        for number, entry in enumerate(evidences, 1):
            available = bool(entry.get("available"))
            score = float(entry.get("support_score") or 0.0)
            item = {
                "number": number,
                "chunk_id": entry.get("chunk_id", ""),
                "path": entry.get("path") or "原代码块已不存在",
                "absolute_path": entry.get("absolute_path", "") if available else "",
                "symbol": entry.get("symbol") or "源码",
                "start_line": entry.get("start_line") or 0,
                "end_line": entry.get("end_line") or 0,
                "score": score,
                "final_score": score,
                "evidence_role": entry.get("role"),
                "unavailable_reason": "" if available else
                "该引用所属的代码块已经不存在（对应版本可能已删除），无法定位源码。",
            }
            if not entry.get("role"):
                # 没有评估记录（向量兜底回答）时不显示无意义的 0 分支持度。
                item["historical"] = True
            items.append(item)
        return items

    def replay(self, messages: list[dict], *, unlinked: bool = False) -> None:
        """回放历史消息；先清空当前内容，避免上一项目的回答残留。"""
        self._clear_feed()
        self._project_ready = True
        self._follow_latest = False
        if unlinked:
            self.add_assistant_notice(
                "这是没有记录版本的旧问答，仅供查看。继续提问会写入当前版本的新会话，不会改动这段记录。",
                "muted")
        for message in messages:
            if message.get("role") == "user":
                self.add_user(str(message.get("content") or ""), message.get("created_at"),
                              message_id=message.get("message_id"), readonly=unlinked)
                continue
            details = message.get("answer_details") or {}
            saved_score = message.get("score") or {}
            # Preserve the original score shown by older releases. Assessment data
            # also covers recordings which do not have a separate displayed score.
            if details.get("score_mode") == "no_code_evidence":
                reliability = {"level": "不适用", "score": None, "reason": saved_score.get("reason")}
            else:
                reliability = {
                    "level": saved_score.get("level") or details.get("level") or "待核验",
                    "score": (saved_score["score"] if saved_score.get("score") is not None
                              else details.get("score")),
                    "reason": saved_score.get("reason"),
                }
            self.add_assistant(str(message.get("content") or ""), reliability=reliability)
            items = self._history_evidence_items(message.get("evidences") or [])
            if items:
                self.add_evidence(items)
            self.add_answer_statistics(details, historical=True)
        self.scroll_to_bottom()

    def clear(self) -> None:
        self.reset_hint("", project_ready=self._project_ready)

    def add_note(self, text: str, tone: str = "muted") -> None:
        self.add_assistant_notice(text, tone)

    def add_assistant_notice(self, text: str, tone: str = "info") -> None:
        """在 AI 消息流中显示提示，避免问答区出现孤立警报文字。"""
        bubble = AssistantBubble("")
        bubble.set_notice(text, tone)
        self._add_row(bubble, False)

    def add_user(self, text: str, created_at: Any = None, *,
                 message_id: str | None = None, readonly: bool = False) -> UserBubble:
        bubble = UserBubble(text, created_at, message_id=message_id, readonly=readonly)
        bubble.delete_button.setEnabled(not self._actions_busy)
        bubble.delete_requested.connect(self.message_delete_requested.emit)
        self._active_turn = bubble
        self._add_row(bubble, True)
        return bubble

    def mark_question_saved(self, created_at: str, message_id: str) -> None:
        turn = self._active_turn
        if turn is not None and turn.created_at == created_at:
            turn.message_id = message_id

    def contains_question(self, bubble: UserBubble) -> bool:
        return bubble in self._sized_widgets

    def remove_question(self, bubble: UserBubble) -> None:
        for row in tuple(self._rows):
            if row.question is bubble:
                self._remove_row(row)
        if self._active_turn is bubble:
            self._active_turn = None
        if not self._rows:
            self.reset_hint("", project_ready=self._project_ready)

    def add_assistant(
        self,
        markdown: str,
        level: str | None = None,
        reason: str = "",
        average_score: float | None = None,
        analysis_note: str = "",
        reliability: dict[str, Any] | None = None,
    ) -> None:
        bubble = AssistantBubble(markdown)
        if level:
            bubble.set_level(level, reason, average_score)
        if analysis_note:
            bubble.set_analysis_note(analysis_note)
        if reliability and reliability.get("level"):
            bubble.set_reliability(str(reliability["level"]), str(reliability.get("reason") or ""),
                                   reliability.get("score"))
        self._add_row(bubble, False)

    def add_answer_statistics(self, details: dict, *, historical: bool = False) -> None:
        self._add_row(AnswerStatisticsCard(details, historical=historical), False)

    def add_evidence(self, items: list[dict[str, Any]], title: str = "引用证据（点击定位源码）") -> None:
        if not items:
            return
        group = QWidget()
        group.setObjectName("evidenceGroup")
        group.setMinimumWidth(0)
        group.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(group)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        direct = sum(item.get("evidence_role") == "direct" for item in items)
        indirect = sum(item.get("evidence_role") in {"supporting", "context"} for item in items)
        low = sum(item.get("evidence_role") == "irrelevant" for item in items)
        unknown = len(items) - direct - indirect - low
        summary = f"代码证据 · 直接证据 {direct} 个 · 间接证据 {indirect} 个"
        if low:
            summary += f" · 低相关 {low} 个"
        if unknown:
            summary += f" · 未评估 {unknown} 个"
        heading = QPushButton(summary + " · 展开")
        heading.setToolTip(f"共 {len(items)} 个代码块；间接证据包括辅助证据和上下文证据。")
        heading.setObjectName("ghostButton")
        heading.setCheckable(True)
        layout.addWidget(heading)
        listing = QWidget()
        listing_layout = QVBoxLayout(listing)
        listing_layout.setContentsMargins(0, 0, 0, 0)
        details = []
        for item in items:
            path = item.get("path", "")
            filename = path.replace("\\", "/").rsplit("/", 1)[-1]
            text = (f"[{item.get('number', '?')}] {item.get('symbol', '源码')} · "
                    f"第 {item.get('start_line', '')}–{item.get('end_line', '')} 行 · {filename}")
            row = _EvidenceToggle(text, text + "\n" + path)
            listing_layout.addWidget(row)
            card = EvidenceCard(item)
            card.activated.connect(self.evidence_activated.emit)
            card.hide()
            listing_layout.addWidget(card)
            def expand(checked, chosen=card, button=row):
                for other_button, other in details:
                    if checked and other is not chosen:
                        other_button.setChecked(False)
                        other.hide()
                chosen.setVisible(checked)
            row.toggled.connect(expand)
            details.append((row, card))
        listing.hide()
        heading.toggled.connect(listing.setVisible)
        heading.toggled.connect(lambda opened: heading.setText(summary + " · " + ("收起" if opened else "展开")))
        layout.addWidget(listing)
        self._add_row(group, False)

    def _show_evidence_details(self, item):
        """编号只打开详情；源码定位在详情内统一执行。"""
        dialog = QDialog(self)
        dialog.setWindowTitle(f"证据 [{item.get('number', '?')}] · {item.get('symbol', '源码')}")
        dialog.resize(520, 360)
        layout = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        card = EvidenceCard(item)
        def locate(payload):
            self.evidence_activated.emit(payload)
            dialog.accept()
        card.activated.connect(locate)
        scroll.setWidget(card)
        layout.addWidget(scroll)
        button = QPushButton("定位源码")
        button.clicked.connect(lambda: locate(dict(item)))
        layout.addWidget(button)
        dialog.exec()

    # ---------------------------------------------------------------- 内部实现

    def _add_row(self, widget: QWidget, align_right: bool | None) -> QWidget:
        row = QWidget()
        row.setObjectName("chatRow")
        row.question = self._active_turn
        self.messages.setCurrentWidget(self.scroll)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        is_system_reply = isinstance(widget, (AssistantBubble, ProgressBubble))
        layout.setSpacing(0)
        if align_right is None:
            layout.addStretch(1)
            layout.addWidget(widget)
            layout.addStretch(1)
        elif align_right:
            layout.addStretch(1)
            layout.addWidget(widget)
        else:
            if is_system_reply:
                reply_group = QWidget()
                reply_group.setObjectName("systemReplyGroup")
                reply_layout = QVBoxLayout(reply_group)
                reply_layout.setContentsMargins(0, 0, 0, 0)
                reply_layout.setSpacing(4)
                reply_icon = QLabel()
                reply_icon.setObjectName("systemReplyIcon")
                reply_icon.setProperty("themeIcon", "robot")
                reply_icon.setPixmap(icon("robot", ACCENT, 15).pixmap(15, 15))
                reply_icon.setFixedSize(28, 28)
                reply_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
                reply_icon.setToolTip("系统回复")
                reply_icon.setAccessibleName("系统回复")
                icon_row = QHBoxLayout()
                icon_row.setContentsMargins(0, 0, 0, 0)
                icon_row.setSpacing(0)
                icon_row.addSpacing(8)
                icon_row.addWidget(reply_icon)
                icon_row.addStretch()
                reply_layout.addLayout(icon_row)
                reply_layout.addWidget(widget)
                layout.addWidget(reply_group)
            else:
                layout.addWidget(widget, 82 if widget.objectName() == "evidenceGroup" else 0)
            layout.addStretch(18 if widget.objectName() == "evidenceGroup" else 1)
        self._rows.append(row)
        self._sized_widgets.append(widget)
        self.feed_layout.insertWidget(self.feed_layout.count() - 1, row)
        self._apply_widths()
        self._scroll_to_bottom()
        return row

    def _remove_row(self, row: QWidget) -> None:
        for widget in row.findChildren(QWidget):
            if widget in self._sized_widgets:
                self._sized_widgets.remove(widget)
        if row in self._rows:
            self._rows.remove(row)
        row.setParent(None)
        row.deleteLater()
        self._scroll_to_bottom()

    def _clear_feed(self) -> None:
        self._reset_stream()
        self._follow_latest = False
        self._scroll_request_pending = False
        for row in self._rows:
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()
        self._sized_widgets.clear()
        self._busy_row = None
        self._active_turn = None

    def _apply_widths(self) -> None:
        available = self.scroll.viewport().width()
        if available <= 0:
            return
        # 用户短消息按内容收缩，长消息最多占消息区的四分之三。
        # 系统回答保持较宽展示，窗口缩放时两者都会重新排版。
        user_limit = max(48, min(available, int(available * 0.75)))
        # Use the full chat width on narrow panels so Markdown and evidence
        # explanations can wrap instead of leaving a large empty gutter.
        assistant_width = max(80, min(available, int(available * 0.82)))
        for widget in self._sized_widgets:
            # 使用最大宽度而不是固定宽度，避免一条历史消息把整个 Chat 面板的
            # minimumSizeHint 永久撑大，导致主分隔条无法继续级联拖动。
            widget.setMinimumWidth(0)
            if isinstance(widget, SystemNote):
                note_width = max(120, min(available, int(available * 0.75)))
                widget.setMaximumWidth(note_width)
            elif isinstance(widget, UserBubble):
                # 保持用户气泡的内容宽度契约。
                widget.bubble.setFixedWidth(widget.preferred_width(user_limit))
            elif isinstance(widget, AssistantBubble):
                # 回答气泡保持宽展示，避免 Markdown 内容被压成窄列。
                widget.setFixedWidth(assistant_width)
                notice = getattr(widget, "_notice_label", None)
                if notice is not None:
                    notice.setFixedWidth(max(120, int(available * 0.75)))
                # The layout may apply the new bubble width on the next Qt
                # pass. Recalculate once more after geometry propagation so
                # narrow panels do not retain a stale, oversized body height.
                QTimer.singleShot(0, widget.body._sync_height)
            elif isinstance(widget, AnswerStatisticsCard):
                widget.setFixedWidth(assistant_width)
            elif isinstance(widget, ProgressBubble):
                progress_limit = max(1, int(available * 0.9))
                widget.setFixedWidth(min(progress_limit, widget.preferred_width(progress_limit)))
            else:
                widget.setMaximumWidth(assistant_width)

    def _scroll_to_bottom(self) -> None:
        self._request_scroll()

    def _request_scroll(self) -> None:
        if not self._follow_latest or self._scroll_request_pending:
            return
        self._scroll_request_pending = True
        QTimer.singleShot(0, self._apply_pending_scroll)

    def _apply_pending_scroll(self) -> None:
        self._scroll_request_pending = False
        if not self._follow_latest:
            return
        try:
            bar = self.scroll.verticalScrollBar()
            self._setting_scroll = True
            bar.setValue(bar.maximum())
        except RuntimeError:
            # 测试或窗口关闭时，Qt 可能已经释放滚动区但仍有一个排队事件。
            return
        finally:
            self._setting_scroll = False

    def _on_scroll_range_changed(self, _minimum: int, _maximum: int) -> None:
        self._request_scroll()

    def _pause_following(self):
        self._follow_latest = False

    def _resume_if_at_bottom(self):
        bar = self.scroll.verticalScrollBar()
        self._follow_latest = bar.value() >= bar.maximum() - 4

    def _on_user_scroll_action(self, _action):
        # actionTriggered 来自滚轮、键盘或滚动条操作；布局变化不触发它。
        bar = self.scroll.verticalScrollBar()
        self._follow_latest = bar.sliderPosition() >= bar.maximum() - 4

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and watched is self.welcome_scroll.viewport():
            self._fit_welcome()
        if watched is self.scroll.viewport() and event.type() == QEvent.Type.Wheel:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                self._pause_following()
                if delta < 0:
                    QTimer.singleShot(0, self._resume_if_at_bottom)
        return super().eventFilter(watched, event)

    def scroll_to_bottom(self) -> None:
        """将对话视图滚动到当前消息流末尾。"""
        self._follow_latest = True
        self._scroll_to_bottom()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        # 窄面板优先保留标题和入口按钮，隐藏只起说明作用的副标题。
        self._header_hint.setText("回答只依据当前版本检索到的代码块"
                                  if self.width() >= 520 else "")
        self._apply_widths()
        # 滚动区在父级 resizeEvent 之后才完成尺寸分配。
        QTimer.singleShot(0, self._apply_widths)
