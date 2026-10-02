"""代码问答面板：气泡消息、Markdown 回答渲染和可点击的证据卡片。

本模块只负责界面表现，不访问数据库、不调用网络接口。检索、问答和源码定位
由主窗口通过信号连接完成，因此该组件可以单独渲染和测试。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .icons import icon
from .theme import ACCENT, current_colors, set_tone


ASK_BUTTON_TEXT = "问答并引用"
BUSY_BUTTON_TEXT = "回答生成中…"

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
    """提问气泡，右对齐、蓝底白字。"""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatBubbleUser")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        self.label = QLabel(text)
        self.label.setObjectName("chatBubbleUserText")
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.label)
    def preferred_width(self, maximum: int) -> int:
        """短消息贴合文字，长消息达到上限后换行。"""
        metrics = self.label.fontMetrics()
        lines = self.label.text().splitlines() or [""]
        text_width = max(metrics.horizontalAdvance(line.expandtabs(4)) for line in lines)
        margins = self.layout().contentsMargins()
        natural = text_width + margins.left() + margins.right() + 2
        return max(48, min(maximum, natural))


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
        natural = text_width + margins.left() + margins.right() + self.spinner.width() + self.layout().spacing()
        return max(160, min(maximum, max(220, natural)))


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

    example_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatWelcomeCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 22, 18, 18)
        layout.setSpacing(9)
        icon_label = QLabel()
        icon_label.setObjectName("chatWelcomeIcon")
        icon_label.setPixmap(icon("robot", ACCENT, 28).pixmap(28, 28))
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignHCenter)
        title = QLabel("你好，我可以帮你理解这个项目")
        title.setObjectName("chatWelcomeTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        intro = QLabel("检索代码结构、分析调用关系，并用可追溯证据回答问题。")
        intro.setObjectName("mutedLabel")
        intro.setWordWrap(True)
        intro.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(intro)
        for text in ("代码检索与调用链分析", "Bug 定位与实现逻辑解释", "引用证据与源码定位"):
            item = QLabel(f"✓  {text}")
            item.setObjectName("chatWelcomeItem")
            layout.addWidget(item)
        examples = QHBoxLayout()
        examples.setSpacing(6)
        for question in ("这个项目的用户登录流程在哪里？", "这里的核心调用链是什么？"):
            button = QPushButton(question)
            button.setObjectName("chatExampleButton")
            button.clicked.connect(lambda _checked=False, value=question: self.example_requested.emit(value))
            examples.addWidget(button)
        layout.addLayout(examples)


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
        tooltip = f"点击定位到 {path}:{start_line}-{end_line}"
        reason = item.get("reason", "")
        if reason:
            tooltip += f"\n可信度依据：{reason}"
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
        symbol.setMinimumWidth(0)
        head.addWidget(symbol, 1)
        if ai_score is not None:
            score_label = QLabel(f"可信度 {score:.2f} · AI {float(ai_score):.2f} · 向量 {float(vector_score or 0):.2f}")
        else:
            score_label = QLabel(f"相似度 {score:.4f}")
        score_label.setObjectName("evidenceScore")
        score_label.setMinimumWidth(0)
        score_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(score_label)
        layout.addLayout(head)

        location = QLabel(f"{path}:{start_line}-{end_line}")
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

    - ``search_requested`` / ``ask_requested`` / ``clear_requested``：用户动作
    - ``evidence_activated``：点击证据卡片，携带 chunk 定位信息
    """

    search_requested = Signal()
    ask_requested = Signal()
    clear_requested = Signal()
    stop_requested = Signal()
    evidence_activated = Signal(dict)
    example_requested = Signal(str)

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
        header.addWidget(hint)
        header.addStretch()
        self.clear_button = QPushButton("清空对话")
        self.clear_button.setObjectName("ghostButton")
        self.clear_button.setIcon(icon("trash", "#46566E", 15))
        self.clear_button.clicked.connect(lambda: self.clear_requested.emit())
        header.addWidget(self.clear_button)
        root.addLayout(header)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("chatScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.verticalScrollBar().rangeChanged.connect(self._on_scroll_range_changed)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scroll_value_changed)
        self.feed = QWidget()
        self.feed.setObjectName("chatFeed")
        self.feed_layout = QVBoxLayout(self.feed)
        self.feed_layout.setContentsMargins(2, 2, 2, 2)
        self.feed_layout.setSpacing(9)
        self.feed_layout.addStretch(1)
        self.scroll.setWidget(self.feed)
        root.addWidget(self.scroll, 1)

        # 固定在消息区底部、输入框上方，不随消息滚动。
        self.stop_button = QPushButton("停止回答")
        self.stop_button.setObjectName("ghostButton")
        self.stop_button.clicked.connect(self.stop_requested.emit)
        self.stop_button.hide()
        root.addWidget(self.stop_button)

        self.input = _QuestionInput()
        self.input.setObjectName("questionInput")
        self.input.setPlaceholderText("例如：这个项目的用户登录流程在哪里实现？")
        self.input.setFixedHeight(96)
        self.input.submitted.connect(lambda: self.ask_requested.emit())
        root.addWidget(self.input)

        actions = QHBoxLayout()
        shortcut_hint = QLabel("Enter 提问\nCtrl+Enter 换行")
        shortcut_hint.setObjectName("mutedLabel")
        actions.addWidget(shortcut_hint)
        actions.addStretch()
        self.search_button = QPushButton("语义检索")
        self.search_button.setObjectName("ghostButton")
        self.search_button.setIcon(icon("search", "#46566E", 15))
        self.search_button.clicked.connect(lambda: self.search_requested.emit())
        actions.addWidget(self.search_button)
        self.ask_button = QPushButton(ASK_BUTTON_TEXT)
        self.ask_button.setIcon(icon("chat", "#FFFFFF", 15))
        self.ask_button.clicked.connect(lambda: self.ask_requested.emit())
        actions.addWidget(self.ask_button)
        root.addLayout(actions)

    # ---------------------------------------------------------------- 输入区

    def question_text(self) -> str:
        return self.input.toPlainText().strip()

    def clear_question(self) -> None:
        self.input.clear()

    def set_busy(self, busy: bool, message: str = "") -> None:
        """切换回答生成中的状态，避免重复提交。"""
        self.ask_button.setEnabled(not busy)
        self.search_button.setEnabled(not busy)
        self.clear_button.setEnabled(not busy)
        self.input.setReadOnly(busy)
        self.ask_button.setText(BUSY_BUTTON_TEXT if busy else ASK_BUTTON_TEXT)
        if busy:
            if self._busy_row is None:
                self._busy_row = self._add_row(ProgressBubble(message or "正在生成回答…"), False)
        elif self._busy_row is not None:
            self._remove_row(self._busy_row)
            self._busy_row = None

    def set_task_state(self, kind, state, busy):
        conversational = busy and kind in {"answer", "search"}
        if not conversational or not getattr(self, "_task_conversational", False):
            self.set_busy(conversational, "正在检索代码…" if kind == "search" else "正在检索代码并生成回答…")
        self._task_conversational = conversational
        self.ask_button.setEnabled(not busy)
        self.search_button.setEnabled(not busy)
        self.clear_button.setEnabled(not busy)
        self.input.setReadOnly(busy)
        stopping = state in {"stopping", "exiting"}
        self.stop_button.setVisible(conversational)
        self.stop_button.setEnabled(conversational and not stopping)
        self.stop_button.setText("正在停止…" if stopping else "停止检索" if kind == "search" else "停止回答")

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
                      analysis_note: str = "") -> None:
        self._stream_timer.stop()
        if self._stream_bubble is None:
            self.add_assistant(text, level, reason, score, analysis_note)
        else:
            self._stream_bubble.body.set_markdown(text)
            if level:
                self._stream_bubble.set_level(level, reason, score)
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

    def reset_hint(self, text: str) -> None:
        self._clear_feed()
        self._welcome = WelcomeCard()
        self._welcome.example_requested.connect(self._set_example_question)
        self._add_row(self._welcome, None)

    def _set_example_question(self, text: str) -> None:
        self.input.setPlainText(text)
        self.input.setFocus()

    def clear(self) -> None:
        self._clear_feed()

    def add_note(self, text: str, tone: str = "muted") -> None:
        self.add_assistant_notice(text, tone)

    def add_assistant_notice(self, text: str, tone: str = "info") -> None:
        """在 AI 消息流中显示提示，避免问答区出现孤立警报文字。"""
        bubble = AssistantBubble("")
        bubble.set_notice(text, tone)
        self._add_row(bubble, False)

    def add_user(self, text: str) -> None:
        self._add_row(UserBubble(text), True)

    def add_assistant(
        self,
        markdown: str,
        level: str | None = None,
        reason: str = "",
        average_score: float | None = None,
        analysis_note: str = "",
    ) -> None:
        bubble = AssistantBubble(markdown)
        if level:
            bubble.set_level(level, reason, average_score)
        if analysis_note:
            bubble.set_analysis_note(analysis_note)
        self._add_row(bubble, False)

    def add_evidence(self, items: list[dict[str, Any]], title: str = "引用证据（点击定位源码）") -> None:
        if not items:
            return
        group = QWidget()
        group.setObjectName("evidenceGroup")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        heading = QLabel(title)
        heading.setObjectName("mutedLabel")
        layout.addWidget(heading)
        for item in items:
            card = EvidenceCard(item)
            card.activated.connect(self.evidence_activated.emit)
            layout.addWidget(card)
        self._add_row(group, False)

    # ---------------------------------------------------------------- 内部实现

    def _add_row(self, widget: QWidget, align_right: bool | None) -> QWidget:
        row = QWidget()
        row.setObjectName("chatRow")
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
                layout.addWidget(widget)
            layout.addStretch(1)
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
        self._welcome = None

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
                widget.setFixedWidth(widget.preferred_width(user_limit))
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
            elif isinstance(widget, ProgressBubble):
                progress_limit = max(160, min(available, int(available * 0.6)))
                widget.setMaximumWidth(widget.preferred_width(progress_limit))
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

    def _on_scroll_value_changed(self, value: int) -> None:
        if self._setting_scroll:
            return
        bar = self.scroll.verticalScrollBar()
        if value < bar.maximum() - 4:
            self._follow_latest = False

    def scroll_to_bottom(self) -> None:
        """将对话视图滚动到当前消息流末尾。"""
        self._follow_latest = True
        self._scroll_to_bottom()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._apply_widths()
