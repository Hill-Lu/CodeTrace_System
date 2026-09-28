"""代码问答面板：气泡消息、Markdown 回答渲染和可点击的证据卡片。

本模块只负责界面表现，不访问数据库、不调用网络接口。检索、问答和源码定位
由主窗口通过信号连接完成，因此该组件可以单独渲染和测试。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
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
from .theme import ACCENT


ASK_BUTTON_TEXT = "问答并引用"
BUSY_BUTTON_TEXT = "回答生成中…"

# 证据可信度的配色：前景色 + 背景色。
LEVEL_STYLES: dict[str, tuple[str, str]] = {
    "高": ("#0F7B3F", "#E4F6EA"),
    "中": ("#9A6400", "#FFF3DA"),
    "低": ("#B4451F", "#FFE9E0"),
}
DEFAULT_LEVEL_STYLE = ("#475569", "#EEF2F7")


class _MarkdownView(QTextBrowser):
    """只读、按内容自动撑高、不抢滚轮的 Markdown 视图。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setOpenExternalLinks(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        # 局部样式表会同时作用于内部 viewport，避免被主窗口的浅灰底色覆盖。
        self.setStyleSheet("background: #FFFFFF; border: none; padding: 0px;")
        self.document().setDocumentMargin(0)
        self.document().setDefaultStyleSheet(
            "pre, code { white-space: pre-wrap; background: #F1F5F9; }"
            "pre { padding: 6px; }"
            "p { margin: 0 0 6px 0; }"
            "ul, ol { margin: 0 0 6px 0; }"
            "h1, h2, h3, h4 { margin: 6px 0 4px 0; }"
        )
        self.document().contentsChanged.connect(self._sync_height)

    def set_markdown(self, text: str) -> None:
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
    """支持 Ctrl+Enter 直接提交的问题输入框。"""

    submitted = Signal()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API name
        is_enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if is_enter and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.submitted.emit()
            return
        super().keyPressEvent(event)


class UserBubble(QFrame):
    """提问气泡，右对齐、蓝底白字。"""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatBubbleUser")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        label = QLabel(text)
        label.setObjectName("chatBubbleUserText")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(label)


class AssistantBubble(QFrame):
    """回答气泡，左对齐、白底边框，正文按 Markdown 渲染。"""

    def __init__(self, markdown: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatBubbleAssistant")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(12, 10, 12, 10)
        self._layout.setSpacing(6)
        self.body = _MarkdownView()
        self.body.set_markdown(markdown)
        self._layout.addWidget(self.body)

    def set_level(self, level: str, reason: str, average_score: float | None) -> None:
        """在回答下方追加证据可信度徽标和说明。"""
        foreground, background = LEVEL_STYLES.get(level, DEFAULT_LEVEL_STYLE)
        text = f"证据可信度：{level}"
        if average_score is not None:
            text += f" · 平均相似度 {average_score:.4f}"
        badge = QLabel(text)
        badge.setWordWrap(True)
        badge.setStyleSheet(
            f"background: {background}; color: {foreground};"
            "border-radius: 8px; padding: 5px 9px; font-weight: 600;"
        )
        if reason:
            badge.setToolTip(reason)
        self._layout.addWidget(badge)
        if reason:
            note = QLabel(reason)
            note.setObjectName("mutedLabel")
            note.setWordWrap(True)
            self._layout.addWidget(note)


class ProgressBubble(QFrame):
    """生成中的占位气泡，带不确定进度条。"""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatBubbleAssistant")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(7)
        label = QLabel(text)
        label.setObjectName("chatBubbleAssistantText")
        label.setWordWrap(True)
        layout.addWidget(label)
        bar = QProgressBar()
        bar.setObjectName("busyBar")
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setFixedHeight(4)
        layout.addWidget(bar)


class SystemNote(QLabel):
    """居中的说明文字，用于欢迎语、检索小结和错误提示。"""

    def __init__(self, text: str, tone: str = "muted", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("chatSystemNoteError" if tone == "error" else "chatSystemNote")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)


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
        score = float(item.get("score", 0.0) or 0.0)

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip(f"点击定位到 {path}:{start_line}-{end_line}")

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
        head.addWidget(symbol, 1)
        score_label = QLabel(f"相似度 {score:.4f}")
        score_label.setObjectName("evidenceScore")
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
    evidence_activated = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatPanel")
        self._rows: list[QWidget] = []
        self._sized_widgets: list[QWidget] = []
        self._busy_row: QWidget | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(9)

        header = QHBoxLayout()
        header.setSpacing(7)
        badge = QLabel()
        badge.setObjectName("sectionIcon")
        badge.setPixmap(icon("chat", ACCENT, 15).pixmap(15, 15))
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
        self.feed = QWidget()
        self.feed.setObjectName("chatFeed")
        self.feed_layout = QVBoxLayout(self.feed)
        self.feed_layout.setContentsMargins(2, 2, 2, 2)
        self.feed_layout.setSpacing(9)
        self.feed_layout.addStretch(1)
        self.scroll.setWidget(self.feed)
        root.addWidget(self.scroll, 1)

        self.input = _QuestionInput()
        self.input.setObjectName("questionInput")
        self.input.setPlaceholderText("例如：这个项目的用户登录流程在哪里实现？")
        self.input.setFixedHeight(96)
        self.input.submitted.connect(lambda: self.ask_requested.emit())
        root.addWidget(self.input)

        actions = QHBoxLayout()
        shortcut_hint = QLabel("Ctrl+Enter 直接提问")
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
        self.ask_button.setText(BUSY_BUTTON_TEXT if busy else ASK_BUTTON_TEXT)
        if busy:
            if self._busy_row is None:
                self._busy_row = self._add_row(ProgressBubble(message or "正在生成回答…"), True)
        elif self._busy_row is not None:
            self._remove_row(self._busy_row)
            self._busy_row = None

    # ---------------------------------------------------------------- 消息流

    def reset_hint(self, text: str) -> None:
        self._clear_feed()
        self.add_note(text)

    def clear(self) -> None:
        self._clear_feed()

    def add_note(self, text: str, tone: str = "muted") -> None:
        self._add_row(SystemNote(text, tone), None)

    def add_user(self, text: str) -> None:
        self._add_row(UserBubble(text), True)

    def add_assistant(
        self,
        markdown: str,
        level: str | None = None,
        reason: str = "",
        average_score: float | None = None,
    ) -> None:
        bubble = AssistantBubble(markdown)
        if level:
            bubble.set_level(level, reason, average_score)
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
        layout.setSpacing(0)
        if align_right is None:
            layout.addStretch(1)
            layout.addWidget(widget)
            layout.addStretch(1)
        elif align_right:
            layout.addStretch(1)
            layout.addWidget(widget)
        else:
            layout.addWidget(widget)
            layout.addStretch(1)
        self._rows.append(row)
        if not isinstance(widget, SystemNote):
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
        for row in self._rows:
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()
        self._sized_widgets.clear()
        self._busy_row = None

    def _apply_widths(self) -> None:
        available = self.scroll.viewport().width()
        if available <= 0:
            return
        limit = max(280, int(available * 0.82))
        for widget in self._sized_widgets:
            widget.setMaximumWidth(limit)

    def _scroll_to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._apply_widths()
