"""代码语义检索工作台主窗口和导入交互。

当前版本已经接入目录和 ZIP 导入、AST 分块、SQLite 查询、向量检索、
源码定位与带代码引用的问答。
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, QSettings, Signal, QThread, QObject, QRect, QSize, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QPainter, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database import Repository
from app.project_service import ProjectService
from app.embedding_service import EmbeddingService
from app.chat_service import ChatService, build_evidence_context, evidence_level
from app.vector_service import VectorService
from ui.chat_panel import ChatPanel
from ui.code_highlighter import CodeHighlighter, language_for_path
from ui.failed_files_dialog import FailedFilesDialog
from ui.settings_dialog import SettingsDialog
from ui.task_progress import ProgressPanel, TaskCancelled


SUPPORTED_SUFFIXES = {
    ".py", ".java", ".js", ".ts", ".tsx", ".jsx", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".go", ".rs", ".kt", ".kts", ".json", ".yaml", ".yml", ".md",
}


# 代码编辑器左侧的行号绘制区域。
class LineNumberArea(QWidget):
    """The narrow gutter that paints source line numbers."""

    def __init__(self, editor: "CodeEditor") -> None:
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API name
        return QSize(self.editor.line_number_area_width(), 0)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self.editor.paint_line_number_area(event)


# 带同步行号栏的只读源码编辑器。
class CodeEditor(QPlainTextEdit):
    """Read-only code editor with a scrolling line-number gutter."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.line_number_area = LineNumberArea(self)
        self.blockCountChanged.connect(self.update_line_number_width)
        self.updateRequest.connect(self.update_line_number_area)
        self.update_line_number_width(0)

    def line_number_area_width(self) -> int:
        digits = max(1, len(str(self.blockCount())))
        return 12 + self.fontMetrics().horizontalAdvance("9") * digits + 10

    def update_line_number_width(self, _block_count: int) -> None:
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)
        self.line_number_area.updateGeometry()
        contents = self.contentsRect()
        self.line_number_area.setGeometry(QRect(contents.left(), contents.top(), self.line_number_area_width(), contents.height()))
        self.line_number_area.update()

    def update_line_number_area(self, rect: QRect, dy: int) -> None:
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(0, rect.y(), self.line_number_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self.update_line_number_width(0)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        contents = self.contentsRect()
        self.line_number_area.setGeometry(QRect(contents.left(), contents.top(), self.line_number_area_width(), contents.height()))

    def paint_line_number_area(self, event) -> None:
        painter = QPainter(self.line_number_area)
        painter.setFont(self.font())
        painter.fillRect(event.rect(), QColor("#F1F5F9"))
        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())
        number_format = self.fontMetrics()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                number = str(block_number + 1)
                painter.setPen(QColor("#64748B"))
                painter.drawText(0, top, self.line_number_area.width() - 8, number_format.height(), Qt.AlignmentFlag.AlignRight, number)
            block = block.next()
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            block_number += 1



class CodeLensWindow(QMainWindow):
    # 首次打开时三个工作区的默认宽度：项目区、代码区、问答区。
    DEFAULT_PANEL_SIZES = (290, 720, 450)

    def __init__(self) -> None:
        super().__init__()
        self.settings = QSettings("ASTSystem", "CodeLens")
        self.project_root: Path | None = None
        app_data = Path.home() / "AppData" / "Local" / "ASTSystem"
        self.repository = Repository(app_data / "data" / "ast_system.sqlite3")
        self.project_service = ProjectService(self.repository, app_data)
        self.embedding_service = EmbeddingService()
        self.chat_service = ChatService()
        self.vector_service = VectorService(app_data, self.repository)
        self.embedding_thread: QThread | None = None
        self.embedding_worker: EmbeddingWorker | None = None
        self.current_version_id: str | None = None
        self.current_project_id: str | None = None
        self.current_conversation_id: str | None = None
        self.answer_thread: QThread | None = None
        self.answer_worker: AnswerWorker | None = None
        self.project_display_name = ""
        # 记录每个工作区被手动调整或隐藏前的宽度，重新显示时按原宽度还原。
        self._panel_widths: dict[int, int] = {}
        self._failed_version_id: str | None = None
        self._active_task: str | None = None
        self.import_thread: QThread | None = None
        self.import_worker: ImportWorker | None = None
        self.setWindowTitle("基于 AST 分块的多语言代码语义检索与可追溯问答系统")
        self.resize(1440, 900)
        self.setMinimumSize(1080, 680)
        self._build_menu()
        self._build_ui()
        self._apply_style()
        self._restore_layout()
        self.statusBar().showMessage("请选择一个项目目录开始")
        QTimer.singleShot(0, self.maybe_show_embedding_wizard)

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu("项目")
        open_action = QAction("打开项目目录", self)
        open_action.setShortcut("Ctrl+O")
        open_action.triggered.connect(self.open_project)
        menu.addAction(open_action)
        zip_action = QAction("导入 ZIP 项目", self)
        zip_action.triggered.connect(self.import_zip)
        menu.addAction(zip_action)
        vector_action = QAction("生成当前版本向量", self)
        vector_action.triggered.connect(self.start_embedding)
        menu.addAction(vector_action)
        rescan_action = QAction("重新扫描当前版本", self)
        rescan_action.triggered.connect(self.rescan_current_version)
        menu.addAction(rescan_action)
        history_action = QAction("查看版本历史", self)
        history_action.triggered.connect(self.show_version_history)
        menu.addAction(history_action)
        menu.addSeparator()
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.close)
        menu.addAction(quit_action)
        settings_menu = self.menuBar().addMenu("设置")
        settings_action = QAction("模型与 API 配置", self)
        settings_action.triggered.connect(self.open_settings)
        settings_menu.addAction(settings_action)

    def _build_ui(self) -> None:
        self.setStatusBar(QStatusBar(self))
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("代码语义检索工作台")
        title.setObjectName("pageTitle")
        subtitle = QLabel("AST 辅助分块 · Embedding 向量化 · FAISS 语义检索 · 可追溯问答")
        subtitle.setObjectName("mutedLabel")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch()
        self.panel_buttons = []
        for label, index in (("项目", 0), ("代码", 1), ("问答", 2)):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setChecked(True)
            button.setObjectName("panelToggle")
            button.toggled.connect(lambda checked, i=index: self.toggle_panel(i, checked))
            self.panel_buttons.append(button)
            header.addWidget(button)
        self.project_label = QLabel("未打开项目")
        self.project_label.setObjectName("projectBadge")
        header.addWidget(self.project_label)
        root.addLayout(header)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setObjectName("mainSplitter")
        self.panel_widgets = [
            self._build_project_panel(),
            self._build_code_panel(),
            self._build_chat_panel(),
        ]
        for widget in self.panel_widgets:
            self.main_splitter.addWidget(widget)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 3)
        self.main_splitter.setStretchFactor(2, 2)
        self.main_splitter.setCollapsible(0, True)
        self.main_splitter.setCollapsible(1, False)
        self.main_splitter.setCollapsible(2, True)
        self.main_splitter.setSizes(list(self.DEFAULT_PANEL_SIZES))
        self.main_splitter.splitterMoved.connect(self._on_splitter_moved)
        root.addWidget(self.main_splitter, 1)

        # 任务进度面板横跨三栏下方，导入和向量化共用同一个面板。
        self.progress_panel = ProgressPanel()
        self.progress_panel.cancel_requested.connect(self.cancel_current_task)
        self.progress_panel.details_requested.connect(self.show_failed_files_for_current)
        root.addWidget(self.progress_panel)
        self.setCentralWidget(central)

    def _build_project_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 8, 0)
        heading = QHBoxLayout()
        heading.addWidget(QLabel("项目文件"))
        heading.addStretch()
        open_button = QPushButton("导入")
        open_button.setMenu(self._project_menu())
        heading.addWidget(open_button)
        layout.addLayout(heading)
        self.file_tree = QTreeWidget()
        self.file_tree.setHeaderLabels(["文件与目录"])
        self.file_tree.itemClicked.connect(self.on_file_selected)
        layout.addWidget(self.file_tree, 1)
        version_row = QHBoxLayout()
        version_row.addWidget(QLabel("版本"))
        self.version_selector = QComboBox()
        self.version_selector.currentIndexChanged.connect(self.on_version_selected)
        version_row.addWidget(self.version_selector, 1)
        rescan_button = QPushButton("重新扫描")
        rescan_button.clicked.connect(self.rescan_current_version)
        version_row.addWidget(rescan_button)
        layout.addLayout(version_row)
        info = QLabel("支持：Python、Java、JavaScript、TypeScript")
        info.setObjectName("mutedLabel")
        info.setWordWrap(True)
        layout.addWidget(info)
        return panel

    def _build_code_panel(self) -> QWidget:
        # 使用垂直分隔条，让源码区域和 AST 表格可以按需调整或折叠。
        panel = QWidget()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 0, 8, 0)
        bar = QHBoxLayout()
        self.file_title = QLabel("代码预览")
        self.file_title.setObjectName("sectionTitle")
        bar.addWidget(self.file_title)
        bar.addStretch()
        self.vector_status_label = QLabel("向量：未生成")
        self.vector_status_label.setObjectName("mutedLabel")
        bar.addWidget(self.vector_status_label)
        self.embed_button = QPushButton("生成向量")
        self.embed_button.clicked.connect(self.start_embedding)
        bar.addWidget(self.embed_button)
        self.location_label = QLabel("未选择文件")
        self.location_label.setObjectName("mutedLabel")
        bar.addWidget(self.location_label)
        layout.addLayout(bar)
        self.code_view = CodeEditor()
        self.code_view.setReadOnly(True)
        self.code_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.code_view.setPlaceholderText("选择左侧代码文件后，这里显示原始代码。")
        self.code_view.setFont(QFont("Consolas", 10))
        self.code_view.setMinimumHeight(120)
        self.code_view.update_line_number_width(0)
        self.highlighter = CodeHighlighter(self.code_view.document())

        self.chunk_table = QTableWidget(0, 8)
        self.chunk_table.setMinimumHeight(0)
        self.chunk_table.setHorizontalHeaderLabels(["文件路径", "语言", "节点", "函数/类名", "起始行", "结束行", "来源", "相似度"])
        self.chunk_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.chunk_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.chunk_table.setSortingEnabled(True)
        self.chunk_table.verticalHeader().setDefaultSectionSize(26)
        self.chunk_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.chunk_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.chunk_table.itemSelectionChanged.connect(self.on_chunk_selected)

        ast_panel = QWidget()
        ast_panel.setMinimumHeight(0)
        ast_layout = QVBoxLayout(ast_panel)
        ast_layout.setContentsMargins(0, 4, 0, 0)
        ast_layout.setSpacing(6)
        ast_bar = QHBoxLayout()
        ast_title = QLabel("AST 代码块")
        ast_title.setObjectName("sectionTitle")
        ast_bar.addWidget(ast_title)
        ast_hint = QLabel("单击行定位源码，单击表头排序")
        ast_hint.setObjectName("mutedLabel")
        ast_bar.addWidget(ast_hint)
        ast_bar.addStretch()
        self.chunk_count_label = QLabel("")
        self.chunk_count_label.setObjectName("mutedLabel")
        ast_bar.addWidget(self.chunk_count_label)
        self.chunk_filter = QLineEdit()
        self.chunk_filter.setPlaceholderText("过滤：路径 / 语言 / 节点 / 符号")
        self.chunk_filter.setClearButtonEnabled(True)
        self.chunk_filter.setFixedWidth(230)
        self.chunk_filter.textChanged.connect(self._apply_chunk_filter)
        ast_bar.addWidget(self.chunk_filter)
        ast_layout.addLayout(ast_bar)
        ast_layout.addWidget(self.chunk_table, 1)
        self._apply_chunk_filter()

        self.code_splitter = QSplitter(Qt.Orientation.Vertical)
        self.code_splitter.setObjectName("codeSplitter")
        self.code_splitter.setHandleWidth(8)
        self.code_splitter.setChildrenCollapsible(False)
        self.code_splitter.addWidget(self.code_view)
        self.code_splitter.addWidget(ast_panel)
        self.code_splitter.handle(1).setToolTip("上下拖动调整 AST 表格；拖到底部隐藏，再向上拖动恢复")
        self.code_splitter.setStretchFactor(0, 3)
        self.code_splitter.setStretchFactor(1, 1)
        self.code_splitter.setCollapsible(0, False)
        self.code_splitter.setCollapsible(1, True)
        self.code_splitter.setSizes([560, 220])
        layout.addWidget(self.code_splitter, 1)
        return panel

    def _build_chat_panel(self) -> QWidget:
        # 问答区由独立组件实现：气泡消息、Markdown 回答和可点击证据卡片。
        self.chat_panel = ChatPanel()
        self.chat_panel.search_requested.connect(self.run_semantic_search)
        self.chat_panel.ask_requested.connect(self.ask_question)
        self.chat_panel.clear_requested.connect(self.clear_chat)
        self.chat_panel.evidence_activated.connect(self.on_evidence_activated)
        self.chat_panel.reset_hint("欢迎使用。导入项目后，可以在这里提问代码结构和实现逻辑。")
        return self.chat_panel

    def _apply_style(self) -> None:
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #F4F7FB; color: #1F2937; }
            QMenuBar { background: #FFFFFF; border-bottom: 1px solid #E5E7EB; padding: 2px; }
            QMenuBar::item { padding: 6px 12px; }
            #panel { background: #F4F7FB; }
            QTreeWidget, QPlainTextEdit { background: #FFFFFF; border: 1px solid #D7E0EA; border-radius: 10px; }
            QTreeWidget { padding: 7px; }
            QTreeWidget::item { padding: 3px 2px; border-radius: 5px; }
            QTreeWidget::item:selected { background: #E7F0FF; color: #1456B8; }
            QPlainTextEdit { padding: 10px; selection-background-color: #DCEAFF; }
            QPushButton { background: #2563EB; color: white; border: none; border-radius: 7px; padding: 7px 14px; }
            QPushButton:hover { background: #1D4ED8; }
            QPushButton:pressed { background: #1746A2; }
            QPushButton:disabled { background: #B9C8DA; color: #F1F5F9; }
            #ghostButton { background: #E8EEF7; color: #4B6381; border: 1px solid #D5E0EE; }
            #ghostButton:hover { background: #DCE9FA; color: #1D4ED8; }
            #ghostButton:pressed { background: #CFE0F6; }
            #ghostButton:disabled { background: #EDF1F7; color: #A2AFC0; border-color: #E2E8F0; }
            #panelToggle { background: #E8EEF7; color: #4B6381; border: 1px solid #D5E0EE; padding: 6px 13px; }
            #panelToggle:hover { background: #DCE9FA; color: #1D4ED8; }
            #panelToggle:checked { background: #2563EB; color: white; border-color: #2563EB; }
            #mainSplitter::handle { background: #DCE5F0; width: 7px; margin: 4px 1px; border-radius: 3px; }
            #codeSplitter::handle { background: #CBD5E1; height: 8px; margin: 2px 0; border-radius: 3px; }
            #codeSplitter::handle:hover { background: #6EA0E8; }
            #mainSplitter::handle:hover { background: #6EA0E8; }
            QScrollBar:vertical { background: #F1F5F9; width: 12px; margin: 3px; border-radius: 6px; }
            QScrollBar::handle:vertical { background: #B9C8DA; min-height: 36px; border-radius: 6px; }
            QScrollBar::handle:vertical:hover { background: #7E9BC0; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
            QScrollBar:horizontal { background: #F1F5F9; height: 12px; margin: 3px; border-radius: 6px; }
            QScrollBar::handle:horizontal { background: #B9C8DA; min-width: 36px; border-radius: 6px; }
            QScrollBar::handle:horizontal:hover { background: #7E9BC0; }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
            #pageTitle { font-size: 22px; font-weight: 700; color: #17365D; }
            #sectionTitle { font-size: 14px; font-weight: 600; }
            #mutedLabel { color: #6B7280; }
            #projectBadge { background: #E8F1FF; color: #1D4ED8; border-radius: 12px; padding: 6px 12px; }
            #chatScroll { background: #F4F7FB; border: none; }
            #chatFeed, #chatRow, #evidenceGroup { background: transparent; }
            #chatBubbleUser { background: #2563EB; border-radius: 12px; }
            #chatBubbleUserText { background: transparent; color: #FFFFFF; }
            #chatBubbleAssistant { background: #FFFFFF; border: 1px solid #D7E0EA; border-radius: 12px; }
            #chatBubbleAssistantText { background: transparent; color: #1F2937; }
            #chatSystemNote { background: transparent; color: #6B7280; }
            #chatSystemNoteError { background: transparent; color: #B91C1C; }
            #evidenceCard { background: #F8FAFF; border: 1px solid #D7E0EA; border-radius: 10px; }
            #evidenceCard:hover { background: #EEF5FF; border-color: #6EA0E8; }
            #evidenceCard:focus { border-color: #2563EB; }
            #evidenceBadge { background: #2563EB; color: #FFFFFF; border-radius: 8px; padding: 1px 7px; font-weight: 600; }
            #evidenceSymbol { background: transparent; color: #17365D; font-weight: 600; }
            #evidenceScore { background: transparent; color: #6B7280; }
            #evidencePath { background: transparent; color: #64748B; }
            #evidenceBar, #busyBar { background: #E2E8F0; border: none; border-radius: 2px; }
            #evidenceBar::chunk { background: #6EA0E8; border-radius: 2px; }
            #busyBar::chunk { background: #2563EB; border-radius: 2px; }
            QDialog { background: #F4F7FB; }
            QGroupBox { background: #FFFFFF; border: 1px solid #D7E0EA; border-radius: 10px; margin-top: 14px; padding: 14px 12px 10px 12px; }
            QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 14px; padding: 0 5px; color: #17365D; font-weight: 600; }
            QGroupBox QLabel { background: transparent; }
            QLineEdit { background: #FFFFFF; border: 1px solid #D7E0EA; border-radius: 7px; padding: 6px 8px; }
            QLineEdit:focus { border-color: #2563EB; }
            QTableWidget { background: #FFFFFF; border: 1px solid #D7E0EA; border-radius: 10px; gridline-color: #EEF2F7; }
            QTableWidget::item { padding: 3px 6px; }
            QTableWidget::item:selected { background: #E7F0FF; color: #1456B8; }
            QHeaderView::section { background: #F1F5F9; color: #46556B; border: none; border-right: 1px solid #E2E8F0; border-bottom: 1px solid #E2E8F0; padding: 6px 8px; }
            #progressPanel { background: #FFFFFF; border: 1px solid #D7E0EA; border-radius: 10px; }
            #progressPanel QLabel { background: transparent; }
            #progressTitle { font-weight: 600; color: #17365D; }
            #taskBar { background: #E2E8F0; border: none; border-radius: 3px; }
            #taskBar::chunk { background: #2563EB; border-radius: 3px; }
            #fieldError { color: #B91C1C; }
        """)

    def toggle_panel(self, index: int, visible: bool) -> None:
        """显示或隐藏工作区，并按用户上次调整的宽度还原。"""
        widget = self.panel_widgets[index]
        if not visible and index == 1:
            # 代码区是主工作区，始终保持可见。
            self.panel_buttons[index].setChecked(True)
            return
        if widget.isVisible() == visible:
            return
        if not visible:
            self._remember_panel_width(index)
        widget.setVisible(visible)
        if visible:
            self._restore_panel_width(index)

    def _remember_panel_width(self, index: int) -> None:
        sizes = self.main_splitter.sizes()
        if 0 <= index < len(sizes) and sizes[index] > 0:
            self._panel_widths[index] = sizes[index]

    def _on_splitter_moved(self, _position: int, _index: int) -> None:
        sizes = self.main_splitter.sizes()
        for index, size in enumerate(sizes):
            if size > 0 and self.panel_widgets[index].isVisible():
                self._panel_widths[index] = size

    def _restore_panel_width(self, index: int) -> None:
        """让重新显示的面板回到之前宽度，其余面板按比例让出空间。"""
        sizes = self.main_splitter.sizes()
        total = sum(sizes)
        if total <= 0:
            return
        others = [i for i, widget in enumerate(self.panel_widgets) if i != index and widget.isVisible()]
        if not others:
            return
        fallback = self.DEFAULT_PANEL_SIZES[index]
        target = min(max(int(self._panel_widths.get(index) or fallback), 200), max(total - 320, 200))
        remaining = total - target
        other_total = sum(sizes[i] for i in others) or 1
        new_sizes = list(sizes)
        for i in others:
            new_sizes[i] = int(round(remaining * sizes[i] / other_total))
        new_sizes[index] = target
        self.main_splitter.setSizes(new_sizes)
        self._on_splitter_moved(0, 0)

    def _save_layout(self) -> None:
        """退出前保存分隔条比例、面板可见性和窗口大小。"""
        self.settings.setValue("layout/main_splitter", self.main_splitter.saveState())
        self.settings.setValue("layout/code_splitter", self.code_splitter.saveState())
        self.settings.setValue(
            "layout/panels",
            "".join("1" if widget.isVisible() else "0" for widget in self.panel_widgets),
        )
        self.settings.setValue("layout/geometry", self.saveGeometry())
        self.settings.sync()

    def _restore_layout(self) -> None:
        geometry = self.settings.value("layout/geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        panels = str(self.settings.value("layout/panels", "111") or "111")
        if len(panels) == len(self.panel_widgets):
            for index, flag in enumerate(panels):
                visible = flag == "1" or index == 1
                button = self.panel_buttons[index]
                button.blockSignals(True)
                button.setChecked(visible)
                button.blockSignals(False)
                self.panel_widgets[index].setVisible(visible)
        state = self.settings.value("layout/main_splitter")
        if state is not None:
            self.main_splitter.restoreState(state)
        code_state = self.settings.value("layout/code_splitter")
        if code_state is not None:
            self.code_splitter.restoreState(code_state)
        self._on_splitter_moved(0, 0)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self._save_layout()
        super().closeEvent(event)

    def open_project(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择项目目录")
        if path:
            self._start_import("directory", Path(path))

    def import_zip(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入 ZIP 项目", "", "ZIP 文件 (*.zip)")
        if path:
            self._start_import("zip", Path(path))

    def _project_menu(self):
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.addAction("打开项目目录", self.open_project)
        menu.addAction("导入 ZIP 项目", self.import_zip)
        menu.addAction("重新扫描当前版本", self.rescan_current_version)
        menu.addAction("查看版本历史", self.show_version_history)
        return menu

    def _start_import(self, source_type: str, path: Path) -> None:
        # 导入放在后台线程中执行，避免扫描大型项目时冻结界面。
        titles = {"zip": "正在导入 ZIP 项目", "rescan": "正在重新扫描当前版本"}
        self._active_task = "import"
        self.progress_panel.start(titles.get(source_type, "正在导入项目目录"))
        self.statusBar().showMessage("准备导入项目…")
        self.import_thread = QThread(self)
        self.import_worker = ImportWorker(self.project_service, source_type, path)
        self.import_worker.moveToThread(self.import_thread)
        self.import_thread.started.connect(self.import_worker.run)
        self.import_worker.finished.connect(self._import_finished)
        self.import_worker.progress.connect(self._import_progress)
        self.import_worker.failed.connect(self._import_failed)
        self.import_worker.cancelled.connect(self._import_cancelled)
        self.import_worker.finished.connect(self.import_thread.quit)
        self.import_worker.failed.connect(self.import_thread.quit)
        self.import_worker.cancelled.connect(self.import_thread.quit)
        self.import_thread.finished.connect(self.import_worker.deleteLater)
        self.import_thread.finished.connect(self.import_thread.deleteLater)
        self.import_thread.start()

    def _import_progress(self, stage: str, current: int, total: int) -> None:
        """在主线程更新进度面板和状态文字。"""
        self.progress_panel.update_progress(stage, current, total)
        self.statusBar().showMessage(
            f"{stage}：{current}/{total}" if total > 0 else f"{stage}：已处理 {current} 个文件"
        )

    def _import_finished(self, version) -> None:
        self._active_task = None
        # 导入完成后刷新项目树、版本标签和 SQLite 中的代码块列表。
        self.current_version_id = version.version_id
        self.current_project_id = version.project_id
        self.load_project(version.root, version.project_name)
        self.populate_chunks(version.version_id)
        self.project_label.setText(f"{version.project_name} · v{version.version_number}")
        self._populate_version_selector(version.project_id, version.version_id)
        self._start_new_conversation()
        self.refresh_vector_status()
        status = f"导入完成：{version.file_count} 个文件，{version.chunk_count} 个代码块，跳过 {version.skipped_count} 个，失败 {version.failed_count} 个"
        self.statusBar().showMessage(status)
        # 失败文件不再弹窗打断流程，改为在进度面板上给出入口。
        self._failed_version_id = version.version_id if version.failed_count else None
        self.progress_panel.finish(status, failed_count=version.failed_count)

    def _import_failed(self, message: str) -> None:
        self._active_task = None
        self.progress_panel.fail(f"导入失败：{message}")
        QMessageBox.critical(self, "导入失败", message)
        self.statusBar().showMessage("项目导入失败")

    def _import_cancelled(self, message: str) -> None:
        self._active_task = None
        removed = self._discard_unfinished_versions()
        detail = f"，已清理 {removed} 条未完成的版本记录" if removed else ""
        self.progress_panel.cancel_done(f"{message}{detail}")
        self.statusBar().showMessage("导入已取消")

    def _discard_unfinished_versions(self) -> int:
        """删除取消导入时留下的 scanning 版本，避免下次导入复用到空版本。"""
        with self.repository.connection() as conn:
            rows = conn.execute("SELECT version_id FROM project_versions WHERE status='scanning'").fetchall()
            for row in rows:
                conn.execute("DELETE FROM project_versions WHERE version_id=?", (row["version_id"],))
        return len(rows)

    def cancel_current_task(self) -> None:
        """取消正在进行的导入或向量化任务。"""
        if self._active_task == "import" and self.import_worker is not None:
            self.import_worker.cancel()
            message = "正在取消导入…"
        elif self._active_task == "embedding" and self.embedding_worker is not None:
            self.embedding_worker.cancel()
            message = "正在取消向量化…"
        else:
            return
        self.progress_panel.cancel_button.setEnabled(False)
        self.statusBar().showMessage(message)

    def show_failed_files_for_current(self) -> None:
        version_id = self._failed_version_id or self.current_version_id
        if version_id:
            self.show_failed_files(version_id)

    def _populate_version_selector(self, project_id: str, selected_version_id: str) -> None:
        """展示一个项目的所有版本，避免重新导入后旧版本不可访问。"""
        self.version_selector.blockSignals(True)
        self.version_selector.clear()
        for version in self.repository.list_versions(project_id):
            label = f"v{version['version_number']} · {version['imported_at'][:19].replace('T', ' ')}"
            self.version_selector.addItem(label, version["version_id"])
        selected_index = self.version_selector.findData(selected_version_id)
        if selected_index >= 0:
            self.version_selector.setCurrentIndex(selected_index)
        self.version_selector.blockSignals(False)

    def on_version_selected(self, _index: int) -> None:
        version_id = self.version_selector.currentData()
        if not version_id or version_id == self.current_version_id:
            return
        version = self.repository.version_details(str(version_id))
        if not version:
            return
        self.current_version_id = str(version["version_id"])
        self.current_project_id = str(version["project_id"])
        root = Path(version["workspace_path"])
        self.load_project(root, str(version["project_name"]))
        self.populate_chunks(self.current_version_id)
        self.project_label.setText(f"{version['project_name']} · v{version['version_number']}")
        self._start_new_conversation()
        self.refresh_vector_status()
        self.statusBar().showMessage(f"已切换到 v{version['version_number']}")

    def rescan_current_version(self) -> None:
        if not self.current_version_id:
            QMessageBox.information(self, "尚未打开项目", "请先导入项目后再重新扫描。")
            return
        self._start_import("rescan", Path(self.current_version_id))

    def show_version_history(self) -> None:
        if not self.current_project_id:
            QMessageBox.information(self, "尚未打开项目", "请先导入项目。")
            return
        versions = self.repository.list_versions(self.current_project_id)
        lines = [
            f"v{row['version_number']} · {row['status']} · {row['imported_at'][:19].replace('T', ' ')}"
            for row in versions
        ]
        QMessageBox.information(self, "版本历史", "\n".join(lines) or "暂无版本记录")

    def show_failed_files(self, version_id: str) -> None:
        failed = self.repository.list_failed_files(version_id)
        if not failed:
            QMessageBox.information(self, "解析失败文件", "当前版本没有解析失败的文件。")
            return
        FailedFilesDialog(failed, self).exec()

    def populate_chunks(self, version_id: str) -> None:
        rows = self.repository.list_chunks(version_id)
        self._fill_chunk_table([
            {
                "relative_path": row["relative_path"],
                "language": row["language"],
                "node_type": row["node_type"],
                "symbol_name": row["symbol_name"] or "（未命名）",
                "start_line": row["start_line"],
                "end_line": row["end_line"],
                "parse_mode": row["parse_mode"],
                "score": None,
                "absolute_path": row["absolute_path"],
            }
            for row in rows
        ])

    def _embedding_config(self) -> dict[str, str]:
        """读取本机 Embedding 配置，不从项目文件读取密钥。"""
        workspace = self.settings.value("embedding/workspace_id", "").strip()
        base_url = self.settings.value("embedding/url", "").strip()
        if not base_url:
            base_url = (f"https://{workspace}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
                        if workspace else "https://dashscope.aliyuncs.com/compatible-mode/v1")
        return {
            "api_key": self.settings.value("embedding/key", "").strip(),
            "base_url": base_url,
            "model": self.settings.value("embedding/model", "text-embedding-v4").strip() or "text-embedding-v4",
            "dimensions": self.settings.value("embedding/dimensions", "1024").strip() or "1024",
            "batch_size": self.settings.value("embedding/batch_size", "10").strip() or "10",
            "top_k": self.settings.value("embedding/top_k", "8").strip() or "8",
        }

    def maybe_show_embedding_wizard(self) -> None:
        if self.settings.value("embedding/wizard_seen", "false") == "true":
            return
        dialog = SettingsDialog(self.settings, self)
        dialog.setWindowTitle("首次使用配置向导")
        dialog.setModal(True)
        dialog.exec()

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        dialog.settings_saved.connect(self._settings_saved)
        dialog.exec()

    def refresh_vector_status(self) -> None:
        """根据本地配置和当前版本索引刷新界面状态。"""
        if not self.current_version_id:
            self.vector_status_label.setText("向量：未打开项目")
            return
        cfg = self._embedding_config()
        if not cfg["api_key"]:
            self.vector_status_label.setText("向量：未配置")
            return
        index = self.repository.find_ready_vector_index(self.current_version_id, cfg["model"], int(cfg["dimensions"]))
        self.vector_status_label.setText("向量：已完成" if index and Path(index["index_path"]).is_file() else "向量：未生成")

    def _settings_saved(self, _values: dict) -> None:
        self.refresh_vector_status()
        self.statusBar().showMessage("模型与 API 配置已保存")

    def _has_embedding_config(self) -> bool:
        if self._embedding_config()["api_key"]:
            return True
        dialog = SettingsDialog(self.settings, self)
        dialog.setWindowTitle("请先配置 Embedding")
        return dialog.exec() == QDialog.DialogCode.Accepted and bool(self._embedding_config()["api_key"])

    def _chat_config(self) -> dict[str, str]:
        return {
            "api_key": self.settings.value("chat/key", "").strip(),
            "base_url": self.settings.value("chat/url", "").strip(),
            "model": self.settings.value("chat/model", "").strip(),
        }

    def _has_chat_config(self) -> bool:
        cfg = self._chat_config()
        if all(cfg.values()):
            return True
        dialog = SettingsDialog(self.settings, self)
        dialog.setWindowTitle("请先配置 Chat API")
        return dialog.exec() == QDialog.DialogCode.Accepted and all(self._chat_config().values())

    def start_embedding(self) -> None:
        if not self.current_version_id:
            QMessageBox.information(self, "尚未打开项目", "请先导入项目并生成 AST 代码块。")
            return
        if not self._has_embedding_config():
            self.statusBar().showMessage("未配置 Embedding API Key")
            return
        chunks = self.repository.list_chunks(self.current_version_id)
        if not chunks:
            QMessageBox.information(self, "没有代码块", "当前版本没有可向量化的代码块。")
            return
        cfg = self._embedding_config()
        existing = self.repository.find_ready_vector_index(self.current_version_id, cfg["model"], int(cfg["dimensions"]))
        if existing and Path(existing["index_path"]).is_file():
            self.refresh_vector_status()
            self.statusBar().showMessage("当前版本已有可用向量索引")
            return
        self.vector_status_label.setText("向量：生成中")
        self.embed_button.setEnabled(False)
        self._active_task = "embedding"
        self.progress_panel.start("正在生成当前版本向量")
        self.embedding_thread = QThread(self)
        self.embedding_worker = EmbeddingWorker(self.embedding_service, self.vector_service, self.repository, self.current_version_id, chunks, cfg)
        self.embedding_worker.moveToThread(self.embedding_thread)
        self.embedding_thread.started.connect(self.embedding_worker.run)
        self.embedding_worker.progress.connect(self._embedding_progress)
        self.embedding_worker.finished.connect(self._embedding_finished)
        self.embedding_worker.failed.connect(self._embedding_failed)
        self.embedding_worker.cancelled.connect(self._embedding_cancelled)
        self.embedding_worker.finished.connect(self.embedding_thread.quit)
        self.embedding_worker.failed.connect(self.embedding_thread.quit)
        self.embedding_worker.cancelled.connect(self.embedding_thread.quit)
        self.embedding_thread.finished.connect(self.embedding_worker.deleteLater)
        self.embedding_thread.finished.connect(self.embedding_thread.deleteLater)
        self.embedding_thread.start()

    def _embedding_progress(self, done: int, total: int) -> None:
        self.progress_panel.update_progress("向量化代码块", done, total)
        self.statusBar().showMessage(f"向量化中：{done}/{total}")

    def _embedding_finished(self, index) -> None:
        self._active_task = None
        self.embed_button.setEnabled(True)
        self.vector_status_label.setText(f"向量：已完成（{index.chunk_count} 个）")
        message = f"向量索引已生成：{index.chunk_count} 个代码块，维度 {index.dimensions}"
        self.statusBar().showMessage(message)
        self.progress_panel.finish(message)

    def _embedding_failed(self, message: str) -> None:
        self._active_task = None
        self.embed_button.setEnabled(True)
        self.vector_status_label.setText("向量：失败")
        self.progress_panel.fail(f"向量化失败：{message}")
        QMessageBox.critical(self, "向量化失败", message)
        self.statusBar().showMessage("向量化失败")

    def _embedding_cancelled(self, message: str) -> None:
        self._active_task = None
        self.embed_button.setEnabled(True)
        self.vector_status_label.setText("向量：未生成")
        self.progress_panel.cancel_done(message)
        self.statusBar().showMessage("向量化已取消")

    def run_semantic_search(self) -> None:
        question = self.chat_panel.question_text()
        if not question or not self.current_version_id:
            return
        if not self._has_embedding_config():
            return
        cfg = self._embedding_config()
        try:
            query_vector = self.embedding_service.embed_query(question, cfg["api_key"], cfg["base_url"], cfg["model"], int(cfg["dimensions"]))
            results = self.vector_service.search(self.current_version_id, query_vector, int(cfg["top_k"]), cfg["model"], int(cfg["dimensions"]))
        except Exception as exc:
            QMessageBox.warning(self, "语义检索失败", str(exc))
            return
        rows = self.repository.list_chunks_by_ids(self.current_version_id, [item.chunk_id for item in results])
        scores = {item.chunk_id: item.score for item in results}
        self._show_search_results(rows, scores)
        self.chat_panel.add_user(question)
        if rows:
            self.chat_panel.add_note(f"语义检索返回 {len(rows)} 个代码块，已按相关度排序。")
            self.chat_panel.add_evidence(self._evidence_items(rows, scores), title="检索结果（点击定位源码）")
        else:
            self.chat_panel.add_note("没有检索到相关代码块，可以换一种问法再试。")
        self.chat_panel.clear_question()
        self.statusBar().showMessage(f"语义检索完成：返回 {len(rows)} 个结果")

    def _evidence_items(self, rows, scores: dict[str, float], limit: int | None = None) -> list[dict]:
        """把代码块行和相似度整理成证据卡片需要的数据。"""
        selected = rows if limit is None else rows[:limit]
        items = []
        for number, row in enumerate(selected, 1):
            items.append({
                "number": number,
                "chunk_id": row["chunk_id"],
                "path": row["relative_path"],
                "symbol": row["symbol_name"] or "未命名",
                "start_line": row["start_line"],
                "end_line": row["end_line"],
                "score": float(scores.get(row["chunk_id"], 0.0)),
                "absolute_path": row["absolute_path"],
            })
        return items

    def _show_search_results(self, rows, scores: dict[str, float]) -> None:
        self._fill_chunk_table([
            {
                "relative_path": row["relative_path"],
                "language": row["language"],
                "node_type": row["node_type"],
                "symbol_name": row["symbol_name"] or "（未命名）",
                "start_line": row["start_line"],
                "end_line": row["end_line"],
                "parse_mode": row["parse_mode"],
                "score": float(scores.get(row["chunk_id"], 0.0)),
                "absolute_path": row["absolute_path"],
            }
            for row in rows
        ])
        # 检索结果按相似度从高到低排列，最相关的代码块排在最前。
        self.chunk_table.sortItems(7, Qt.SortOrder.DescendingOrder)

    def _fill_chunk_table(self, records: list[dict]) -> None:
        """统一填充 AST 表格；填充期间关闭排序和信号，避免行序跳动和误触发定位。"""
        self.chunk_table.setSortingEnabled(False)
        self.chunk_table.blockSignals(True)
        self.chunk_table.setRowCount(0)
        for record in records:
            index = self.chunk_table.rowCount()
            self.chunk_table.insertRow(index)
            self._set_chunk_row(index, record)
        self.chunk_table.blockSignals(False)
        self.chunk_table.setSortingEnabled(True)
        self._apply_chunk_filter()

    def _set_chunk_row(self, index: int, record: dict) -> None:
        for column, key in enumerate(("relative_path", "language", "node_type", "symbol_name")):
            item = QTableWidgetItem(str(record[key]))
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, record["absolute_path"])
            self.chunk_table.setItem(index, column, item)
        for column, key in ((4, "start_line"), (5, "end_line")):
            item = QTableWidgetItem()
            # 行号写成数值，表头排序时按数字大小而不是字符串顺序比较。
            item.setData(Qt.ItemDataRole.DisplayRole, int(record[key]))
            self.chunk_table.setItem(index, column, item)
        self.chunk_table.setItem(index, 6, QTableWidgetItem(str(record["parse_mode"])))
        score_item = QTableWidgetItem()
        if record.get("score") is not None:
            score_item.setData(Qt.ItemDataRole.DisplayRole, float(record["score"]))
        self.chunk_table.setItem(index, 7, score_item)

    def _apply_chunk_filter(self) -> None:
        """按路径、语言、节点类型、符号名和解析方式过滤表格行。"""
        keyword = self.chunk_filter.text().strip().lower()
        visible = 0
        for row in range(self.chunk_table.rowCount()):
            matched = True
            if keyword:
                matched = keyword in " ".join(
                    self._cell_text(row, column) for column in (0, 1, 2, 3, 6)
                ).lower()
            self.chunk_table.setRowHidden(row, not matched)
            visible += 1 if matched else 0
        total = self.chunk_table.rowCount()
        self.chunk_count_label.setText(f"显示 {visible} / {total} 个代码块" if total else "暂无代码块")

    def _cell_text(self, row: int, column: int) -> str:
        item = self.chunk_table.item(row, column)
        return item.text() if item is not None else ""

    def on_chunk_selected(self) -> None:
        # 表格选中代码块后，打开文件并把光标定位到起始行。
        selected = self.chunk_table.selectedItems()
        if not selected: return
        row = selected[0].row()
        path = Path(self.chunk_table.item(row, 0).data(Qt.ItemDataRole.UserRole))
        start_line = int(self.chunk_table.item(row, 4).text())
        end_line = int(self.chunk_table.item(row, 5).text())
        self._reveal_location(path, start_line, end_line)

    def on_evidence_activated(self, payload: dict) -> None:
        """点击问答区的证据卡片后，打开对应源码并高亮证据行区间。"""
        absolute_path = payload.get("absolute_path")
        if not absolute_path:
            QMessageBox.information(self, "无法定位源码", "该证据没有关联到本地文件路径。")
            return
        path = Path(absolute_path)
        if not path.is_file():
            QMessageBox.warning(self, "文件不存在", f"找不到文件：{absolute_path}")
            return
        self._reveal_location(path, int(payload.get("start_line") or 1), int(payload.get("end_line") or 0))
        self.statusBar().showMessage(
            f"已定位证据 [{payload.get('number', '?')}] {payload.get('path', path.name)}"
            f":{payload.get('start_line')}-{payload.get('end_line')}"
        )

    def _reveal_location(self, path: Path, start_line: int, end_line: int = 0) -> None:
        """打开文件、滚动到起始行并高亮代码块占用的行区间。"""
        self._show_file(path)
        self.location_label.setText(f"{self._display_path(path)}:{start_line}-{end_line or start_line}")
        self._select_lines(start_line, end_line)

    def _select_lines(self, start_line: int, end_line: int = 0) -> None:
        document = self.code_view.document()
        start_block = document.findBlockByNumber(max(0, start_line - 1))
        if not start_block.isValid():
            return
        cursor = QTextCursor(start_block)
        if end_line > start_line:
            last_index = min(end_line - 1, document.blockCount() - 1)
            end_block = document.findBlockByNumber(max(0, last_index))
            if end_block.isValid():
                cursor.setPosition(end_block.position() + max(0, end_block.length() - 1), QTextCursor.MoveMode.KeepAnchor)
        self.code_view.setTextCursor(cursor)
        # setTextCursor 会把选区末尾滚进视野，长代码块定位后就只能看到块尾。
        # 等文档布局刷新后再把证据块起始行滚到顶部。
        QTimer.singleShot(0, lambda: self._scroll_to_line(start_line))

    def _scroll_to_line(self, line: int) -> None:
        block = self.code_view.document().findBlockByNumber(max(0, line - 1))
        if not block.isValid():
            return
        # QPlainTextEdit 的垂直滚动条以行为单位，这里把像素偏移换算成行数再定位。
        offset = self.code_view.blockBoundingGeometry(block).translated(self.code_view.contentOffset()).top()
        block_height = max(1.0, self.code_view.blockBoundingRect(block).height())
        bar = self.code_view.verticalScrollBar()
        # 偏移可能为负（目标行在视野上方），此时需要向上回滚，不能截断到 0。
        bar.setValue(bar.value() + int(round(offset / block_height)) - 1)

    def load_project(self, root: Path, display_name: str | None = None) -> None:
        self.project_root = root
        self.project_display_name = display_name or root.name or str(root)
        self.project_label.setText(self.project_display_name)
        self.file_tree.clear()
        root_item = QTreeWidgetItem([self.project_display_name])
        root_item.setData(0, Qt.ItemDataRole.UserRole, str(root))
        self.file_tree.addTopLevelItem(root_item)
        self._add_children(root_item, root)
        root_item.setExpanded(True)
        self.statusBar().showMessage(f"已加载项目：{root}")

    def _add_children(self, parent_item: QTreeWidgetItem, folder: Path) -> None:
        try:
            entries = sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except OSError:
            return
        for entry in entries:
            if entry.name in {".git", ".venv", ".venv311", ".venv313", ".venv314", "venv", "node_modules", "__pycache__", "build", "dist", "target", "bin", ".gradle"}:
                continue
            if entry.is_dir():
                child = QTreeWidgetItem([entry.name])
                child.setData(0, Qt.ItemDataRole.UserRole, str(entry))
                parent_item.addChild(child)
                self._add_children(child, entry)
            elif entry.suffix.lower() in SUPPORTED_SUFFIXES:
                child = QTreeWidgetItem([entry.name])
                child.setData(0, Qt.ItemDataRole.UserRole, str(entry))
                parent_item.addChild(child)

    def on_file_selected(self, item: QTreeWidgetItem, _column: int) -> None:
        path = Path(item.data(0, Qt.ItemDataRole.UserRole) or "")
        if not path.is_file():
            return
        self._show_file(path)

    def _show_file(self, path: Path) -> None:
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            content = path.read_text(encoding="gb18030", errors="replace")
        except OSError as exc:
            QMessageBox.warning(self, "读取失败", str(exc))
            return
        self.file_title.setText(path.name)
        self.location_label.setText(self._display_path(path))
        # 切换文件时同步高亮语言，避免用上一种语言的规则渲染当前源码。
        self.highlighter.set_language(language_for_path(path))
        self.code_view.setPlainText(content)
        self.statusBar().showMessage(f"已打开：{self._display_path(path)}")

    def _display_path(self, path: Path) -> str:
        if self.project_root:
            try:
                return self.project_display_name + "/" + path.resolve().relative_to(self.project_root.resolve()).as_posix()
            except ValueError:
                pass
        return path.name

    def ask_question(self) -> None:
        question = self.chat_panel.question_text()
        if not question or not self.current_version_id:
            return
        if not self._has_embedding_config() or not self._has_chat_config():
            return
        self.chat_panel.add_user(question)
        self.chat_panel.clear_question()
        self.chat_panel.set_busy(True, "正在检索代码并生成带引用的回答…")
        self.statusBar().showMessage("正在检索代码并生成带引用的回答…")
        self.answer_thread = QThread(self)
        self.answer_worker = AnswerWorker(
            self.embedding_service,
            self.vector_service,
            self.repository,
            self.chat_service,
            self.current_version_id,
            question,
            self._embedding_config(),
            self._chat_config(),
        )
        self.answer_worker.moveToThread(self.answer_thread)
        self.answer_thread.started.connect(self.answer_worker.run)
        self.answer_worker.finished.connect(self._answer_finished)
        self.answer_worker.failed.connect(self._answer_failed)
        self.answer_worker.finished.connect(self.answer_thread.quit)
        self.answer_worker.failed.connect(self.answer_thread.quit)
        self.answer_thread.finished.connect(self.answer_worker.deleteLater)
        self.answer_thread.finished.connect(self.answer_thread.deleteLater)
        self.answer_thread.start()

    def _answer_finished(self, payload: dict) -> None:
        self.chat_panel.set_busy(False)
        if not self.current_project_id:
            return
        self._ensure_conversation()
        now = datetime.now(timezone.utc).isoformat()
        question_message_id, answer_message_id = str(uuid4()), str(uuid4())
        self.repository.save_message(question_message_id, self.current_conversation_id, "user", payload["question"], now)
        self.repository.save_message(answer_message_id, self.current_conversation_id, "assistant", payload["answer"], now)
        evidence_rows = [
            (str(uuid4()), answer_message_id, item["chunk_id"], f"[{item['number']}] {item['path']}:{item['start_line']}-{item['end_line']}")
            for item in payload["evidence"]
        ]
        self.repository.save_evidences(evidence_rows)
        level, reason = evidence_level(payload["average_score"])
        self.repository.save_evidence_score(str(uuid4()), answer_message_id, payload["average_score"], level, reason)
        self._show_search_results(payload["rows"], payload["scores"])
        self.chat_panel.add_assistant(payload["answer"], level, reason, payload["average_score"])
        rows_by_chunk = {row["chunk_id"]: row for row in payload["rows"]}
        items = []
        for item in payload["evidence"]:
            entry = dict(item)
            entry["absolute_path"] = rows_by_chunk.get(item["chunk_id"], {}).get("absolute_path", "")
            items.append(entry)
        self.chat_panel.add_evidence(items)
        self.statusBar().showMessage(f"问答完成：引用 {len(payload['evidence'])} 个代码块")

    def _answer_failed(self, message: str) -> None:
        self.chat_panel.set_busy(False)
        self.chat_panel.add_note(f"问答失败：{message}", tone="error")
        self.statusBar().showMessage("代码问答失败")

    def _start_new_conversation(self) -> None:
        self.current_conversation_id = None
        self.clear_chat()

    def _ensure_conversation(self) -> None:
        if self.current_conversation_id or not self.current_project_id:
            return
        self.current_conversation_id = str(uuid4())
        self.repository.create_conversation(self.current_conversation_id, self.current_project_id, datetime.now(timezone.utc).isoformat())

    def clear_chat(self) -> None:
        self.current_conversation_id = None
        self.chat_panel.reset_hint("对话已清空。提问后将基于检索到的代码块生成带引用的回答。")



class AnswerWorker(QObject):
    """在后台完成查询向量化、检索与 Chat 回答，避免阻塞界面。"""

    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, embedding_service, vector_service, repository, chat_service, version_id, question, embedding_config, chat_config) -> None:
        super().__init__()
        self.embedding_service = embedding_service
        self.vector_service = vector_service
        self.repository = repository
        self.chat_service = chat_service
        self.version_id = version_id
        self.question = question
        self.embedding_config = embedding_config
        self.chat_config = chat_config

    def run(self) -> None:
        try:
            dimensions = int(self.embedding_config["dimensions"])
            query = self.embedding_service.embed_query(
                self.question,
                self.embedding_config["api_key"],
                self.embedding_config["base_url"],
                self.embedding_config["model"],
                dimensions,
            )
            results = self.vector_service.search(
                self.version_id,
                query,
                int(self.embedding_config["top_k"]),
                self.embedding_config["model"],
                dimensions,
            )
            rows = self.repository.list_chunks_by_ids(self.version_id, [item.chunk_id for item in results])
            if not rows:
                raise RuntimeError("没有检索到可用于回答的代码块")
            scores = {item.chunk_id: item.score for item in results}
            context, evidence = build_evidence_context(rows, scores)
            answer = self.chat_service.answer(
                self.question,
                context,
                self.chat_config["api_key"],
                self.chat_config["base_url"],
                self.chat_config["model"],
            )
            average_score = sum(item["score"] for item in evidence) / len(evidence)
            self.finished.emit({
                "question": self.question,
                "answer": answer,
                "rows": rows,
                "scores": scores,
                "evidence": evidence,
                "average_score": average_score,
            })
        except Exception as exc:
            self.failed.emit(str(exc))


class EmbeddingWorker(QObject):
    """后台生成当前版本向量并创建本地索引。"""
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)
    progress = Signal(int, int)

    def __init__(self, embedding_service, vector_service, repository, version_id, chunks, config) -> None:
        super().__init__()
        self.embedding_service = embedding_service
        self.vector_service = vector_service
        self.repository = repository
        self.version_id = version_id
        self.chunks = chunks
        self.config = config
        self._cancelled = False

    def cancel(self) -> None:
        """由主线程调用，在下一批向量化开始前中断任务。"""
        self._cancelled = True

    def run(self) -> None:
        try:
            batch_size = max(1, min(int(self.config["batch_size"]), 10))
            self.embedding_service.batch_size = batch_size
            total = len(self.chunks)
            results = []
            # 自己按批驱动，才能在批与批之间检查取消状态；
            # 索引只在全部完成后才建立，取消不会留下半成品索引。
            for start in range(0, total, batch_size):
                if self._cancelled:
                    self.cancelled.emit(f"已取消向量化，中断时已完成 {len(results)}/{total} 个代码块")
                    return
                batch = self.chunks[start:start + batch_size]
                results.extend(self.embedding_service.embed_chunks(
                    batch, self.config["api_key"], self.config["base_url"],
                    self.config["model"], int(self.config["dimensions"])))
                self.progress.emit(min(start + batch_size, total), total)
            index = self.vector_service.build_index(
                self.version_id, results, self.config["model"], int(self.config["dimensions"]))
            self.finished.emit(index)
        except Exception as exc:
            self.failed.emit(str(exc))


# 后台导入工作对象，避免扫描大型项目时阻塞 Qt 主线程。
class ImportWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)
    progress = Signal(str, int, int)

    def __init__(self, service: ProjectService, source_type: str, path: Path) -> None:
        super().__init__()
        self.service, self.source_type, self.path = service, source_type, path
        self._cancelled = False
        self.service.progress = self._report_progress

    def cancel(self) -> None:
        """由主线程调用，在下一次进度回调时中断导入。"""
        self._cancelled = True

    def _report_progress(self, stage: str, current: int, total: int) -> None:
        # ProjectService 在解压、扫描和逐文件解析的循环里都会回调进度，
        # 在这里抛异常即可中断导入；此时版本记录尚未写入文件与代码块。
        if self._cancelled:
            raise TaskCancelled("已取消导入")
        self.progress.emit(stage, current, total)

    def run(self) -> None:
        try:
            if self.source_type == "zip":
                version = self.service.import_zip(self.path)
            elif self.source_type == "rescan":
                version = self.service.rescan(str(self.path))
            else:
                version = self.service.import_directory(self.path)
            self.finished.emit(version)
        except TaskCancelled as exc:
            self.cancelled.emit(str(exc))
        except Exception as exc:
            self.failed.emit(str(exc))


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("AST System")
    app.setOrganizationName("ASTSystem")
    window = CodeLensWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
