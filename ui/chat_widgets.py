"""问答区独立纯展示子组件：消息气泡、Markdown 视图、欢迎卡与可点击证据卡片。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .icons import icon
from .theme import current_colors, set_tone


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
            detail_name = "mutedLabel"
            limitation.setObjectName(detail_name)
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
