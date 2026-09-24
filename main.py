"""代码语义检索工作台主窗口和导入交互。

当前版本已经接入目录和 ZIP 导入、AST 分块、SQLite 查询以及源码定位；
向量检索和问答接口安排在后续阶段。
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QSettings, Signal, QThread, QObject, QRect, QSize
from PySide6.QtGui import QAction, QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database import Repository
from app.project_service import ProjectService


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



class CodeHighlighter(QSyntaxHighlighter):
    """A deliberately small highlighter for the initial code preview."""

    def highlightBlock(self, text: str) -> None:  # noqa: N802 - Qt API name
        keywords = {
            "class", "def", "function", "return", "import", "from", "public",
            "private", "protected", "static", "void", "new", "if", "else", "for",
            "while", "try", "catch", "const", "let", "var", "async", "await",
        }
        fmt = QTextCharFormat()
        fmt.setForeground(QColor("#569CD6"))
        for word in keywords:
            start = 0
            while True:
                index = text.find(word, start)
                if index < 0:
                    break
                before = text[index - 1] if index else " "
                after_index = index + len(word)
                after = text[after_index] if after_index < len(text) else " "
                if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
                    self.setFormat(index, len(word), fmt)
                start = after_index


class SettingsDialog(QDialog):
    settings_saved = Signal(dict)

    def __init__(self, settings: QSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("模型与 API 设置")
        self.setMinimumWidth(520)

        form = QFormLayout()
        self.chat_url = QLineEdit(settings.value("chat/url", ""))
        self.chat_model = QLineEdit(settings.value("chat/model", ""))
        self.chat_key = QLineEdit(settings.value("chat/key", ""))
        self.chat_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.embedding_url = QLineEdit(settings.value("embedding/url", ""))
        self.embedding_model = QLineEdit(settings.value("embedding/model", "text-embedding-v4"))
        self.embedding_key = QLineEdit(settings.value("embedding/key", ""))
        self.embedding_key.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Chat API 地址", self.chat_url)
        form.addRow("Chat 模型", self.chat_model)
        form.addRow("Chat API 密钥", self.chat_key)
        form.addRow("Embedding API 地址", self.embedding_url)
        form.addRow("Embedding 模型", self.embedding_model)
        form.addRow("Embedding API 密钥", self.embedding_key)

        note = QLabel("密钥只保存到本机配置，不写入项目代码。")
        note.setObjectName("mutedLabel")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("配置模型后，后续阶段即可接入代码向量化和问答。"))
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

    def save(self) -> None:
        values = {
            "chat/url": self.chat_url.text().strip(),
            "chat/model": self.chat_model.text().strip(),
            "chat/key": self.chat_key.text(),
            "embedding/url": self.embedding_url.text().strip(),
            "embedding/model": self.embedding_model.text().strip(),
            "embedding/key": self.embedding_key.text(),
        }
        for key, value in values.items():
            self.settings.setValue(key, value)
        self.settings.sync()
        self.settings_saved.emit(values)
        self.accept()


class CodeLensWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.settings = QSettings("ASTSystem", "CodeLens")
        self.project_root: Path | None = None
        app_data = Path.home() / "AppData" / "Local" / "ASTSystem"
        self.repository = Repository(app_data / "data" / "ast_system.sqlite3")
        self.project_service = ProjectService(self.repository, app_data)
        self.current_version_id: str | None = None
        self.project_display_name = ""
        self.setWindowTitle("基于 AST 分块的多语言代码语义检索与可追溯问答系统")
        self.resize(1440, 900)
        self.setMinimumSize(1080, 680)
        self._build_menu()
        self._build_ui()
        self._apply_style()
        self.statusBar().showMessage("请选择一个项目目录开始")

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu("项目")
        open_action = QAction("打开项目目录", self)
        open_action.setShortcut("Ctrl+O")
        open_action.triggered.connect(self.open_project)
        menu.addAction(open_action)
        zip_action = QAction("导入 ZIP 项目", self)
        zip_action.triggered.connect(self.import_zip)
        menu.addAction(zip_action)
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
        self.main_splitter.setSizes([290, 720, 450])
        root.addWidget(self.main_splitter, 1)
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
        CodeHighlighter(self.code_view.document())

        self.chunk_table = QTableWidget(0, 7)
        self.chunk_table.setMinimumHeight(0)
        self.chunk_table.setHorizontalHeaderLabels(["文件路径", "语言", "节点", "函数/类名", "起始行", "结束行", "来源"])
        self.chunk_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.chunk_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.chunk_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.chunk_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.chunk_table.itemSelectionChanged.connect(self.on_chunk_selected)

        ast_panel = QWidget()
        ast_panel.setMinimumHeight(0)
        ast_layout = QVBoxLayout(ast_panel)
        ast_layout.setContentsMargins(0, 4, 0, 0)
        ast_hint = QLabel("AST 代码块（拖动上方分隔条调整高度，向下拖动可隐藏）")
        ast_hint.setObjectName("mutedLabel")
        ast_layout.addWidget(ast_hint)
        ast_layout.addWidget(self.chunk_table, 1)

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
        panel = QWidget()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(QLabel("代码问答"))
        top.addStretch()
        clear = QPushButton("清空")
        clear.clicked.connect(self.clear_chat)
        top.addWidget(clear)
        layout.addLayout(top)
        self.chat_history = QListWidget()
        welcome = QListWidgetItem("欢迎使用。导入项目后，可以在这里提问代码结构和实现逻辑。")
        welcome.setTextAlignment(Qt.AlignmentFlag.AlignLeft)
        self.chat_history.addItem(welcome)
        layout.addWidget(self.chat_history, 1)
        self.question_input = QPlainTextEdit()
        self.question_input.setFixedHeight(100)
        self.question_input.setPlaceholderText("例如：这个项目的用户登录流程在哪里实现？")
        layout.addWidget(self.question_input)
        buttons = QHBoxLayout()
        buttons.addWidget(QLabel("首版页面：问答接口待接入"))
        buttons.addStretch()
        ask = QPushButton("发送问题")
        ask.clicked.connect(self.ask_question)
        buttons.addWidget(ask)
        layout.addLayout(buttons)
        return panel

    def _apply_style(self) -> None:
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #F4F7FB; color: #1F2937; }
            QMenuBar { background: #FFFFFF; border-bottom: 1px solid #E5E7EB; padding: 2px; }
            QMenuBar::item { padding: 6px 12px; }
            #panel { background: #F4F7FB; }
            QTreeWidget, QPlainTextEdit, QListWidget { background: #FFFFFF; border: 1px solid #D7E0EA; border-radius: 10px; }
            QTreeWidget, QListWidget { padding: 7px; }
            QTreeWidget::item { padding: 3px 2px; border-radius: 5px; }
            QTreeWidget::item:selected { background: #E7F0FF; color: #1456B8; }
            QPlainTextEdit { padding: 10px; selection-background-color: #DCEAFF; }
            QPushButton { background: #2563EB; color: white; border: none; border-radius: 7px; padding: 7px 14px; }
            QPushButton:hover { background: #1D4ED8; }
            QPushButton:pressed { background: #1746A2; }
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
        """)

    def toggle_panel(self, index: int, visible: bool) -> None:
        """Show or hide one of the three work areas while keeping the splitter usable."""
        widget = self.panel_widgets[index]
        if not visible and index == 1:
            # The code area is the main workspace and is always kept visible.
            self.panel_buttons[index].setChecked(True)
            return
        widget.setVisible(visible)
        if visible:
            self.main_splitter.setSizes([290, 720, 450])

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
        return menu

    def _start_import(self, source_type: str, path: Path) -> None:
        # 导入放在后台线程中执行，避免扫描大型项目时冻结界面。
        self.statusBar().showMessage("正在扫描项目，请稍候…")
        self.import_thread = QThread(self)
        self.import_worker = ImportWorker(self.project_service, source_type, path)
        self.import_worker.moveToThread(self.import_thread)
        self.import_thread.started.connect(self.import_worker.run)
        self.import_worker.finished.connect(self._import_finished)
        self.import_worker.failed.connect(self._import_failed)
        self.import_worker.finished.connect(self.import_thread.quit)
        self.import_worker.failed.connect(self.import_thread.quit)
        self.import_thread.finished.connect(self.import_worker.deleteLater)
        self.import_thread.finished.connect(self.import_thread.deleteLater)
        self.import_thread.start()

    def _import_finished(self, version) -> None:
        # 导入完成后刷新项目树、版本标签和 SQLite 中的代码块列表。
        self.current_version_id = version.version_id
        self.load_project(version.root, version.project_name)
        self.populate_chunks(version.version_id)
        self.project_label.setText(f"{version.project_name} · v{version.version_number}")
        self.statusBar().showMessage(f"导入完成：{version.file_count} 个文件，{version.chunk_count} 个代码块，跳过 {version.skipped_count} 个")

    def _import_failed(self, message: str) -> None:
        QMessageBox.critical(self, "导入失败", message)
        self.statusBar().showMessage("项目导入失败")

    def populate_chunks(self, version_id: str) -> None:
        rows = self.repository.list_chunks(version_id)
        self.chunk_table.setRowCount(0)
        for row in rows:
            index = self.chunk_table.rowCount()
            self.chunk_table.insertRow(index)
            values = [row["relative_path"], row["language"], row["node_type"], row["symbol_name"] or "（未命名）", str(row["start_line"]), str(row["end_line"]), row["parse_mode"]]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0: item.setData(Qt.ItemDataRole.UserRole, row["absolute_path"])
                self.chunk_table.setItem(index, column, item)

    def on_chunk_selected(self) -> None:
        # 表格选中代码块后，打开文件并把光标定位到起始行。
        selected = self.chunk_table.selectedItems()
        if not selected: return
        row = selected[0].row()
        path = Path(self.chunk_table.item(row, 0).data(Qt.ItemDataRole.UserRole))
        self._show_file(path)
        self.location_label.setText(f"{self._display_path(path)}:{self.chunk_table.item(row, 4).text()}-{self.chunk_table.item(row, 5).text()}")
        cursor = self.code_view.textCursor()
        cursor.movePosition(cursor.MoveOperation.Start)
        cursor.movePosition(cursor.MoveOperation.Down, cursor.MoveMode.MoveAnchor, int(self.chunk_table.item(row, 4).text()) - 1)
        self.code_view.setTextCursor(cursor)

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
        question = self.question_input.toPlainText().strip()
        if not question:
            return
        self.chat_history.addItem(QListWidgetItem(f"我：{question}"))
        self.chat_history.addItem(QListWidgetItem("系统：问答接口将在后续阶段接入 Embedding 检索和 Chat API。"))
        self.question_input.clear()
        self.chat_history.scrollToBottom()

    def clear_chat(self) -> None:
        self.chat_history.clear()
        self.chat_history.addItem(QListWidgetItem("对话已清空。"))

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        dialog.settings_saved.connect(lambda _values: self.statusBar().showMessage("模型与 API 配置已保存"))
        dialog.exec()


# 后台导入工作对象，避免扫描大型项目时阻塞 Qt 主线程。
class ImportWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, service: ProjectService, source_type: str, path: Path) -> None:
        super().__init__()
        self.service, self.source_type, self.path = service, source_type, path

    def run(self) -> None:
        try:
            version = self.service.import_zip(self.path) if self.source_type == "zip" else self.service.import_directory(self.path)
            self.finished.emit(version)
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





