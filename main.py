"""代码问答工作台主窗口和导入交互。

当前版本已经接入目录和 ZIP 导入、AST 分块、SQLite 查询、向量检索、
源码定位与带代码引用的问答。
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, QSettings, QRect, QSize, QTimer, QEvent, QLockFile, QUrl
from PySide6.QtGui import QAction, QColor, QFont, QPainter, QTextCursor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QMenu,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QSizePolicy,
    QSplitterHandle,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.storage.database import Repository
from app.storage.storage_paths import application_data_dir, DATABASE_FILENAME
from app.storage.model_settings import ModelSettings, migrate_model_settings
from app.projects.project_service import ProjectService
from app.projects.project_availability import project_availability
from app.retrieval.embedding_service import EmbeddingService
from app.qa.chat_service import (ChatService, build_conversation_context,
                              build_evidence_context, evidence_level)
from app.retrieval.vector_service import VectorService
from ui.chat_panel import ChatPanel
from ui.combo_box import RoundedComboBox
from ui.code_highlighter import CodeHighlighter, HighlightTheme, language_for_path
from ui.failed_files_dialog import FailedFilesDialog
from ui.app_header import AppHeader
from ui.icons import file_icon, icon
from ui.settings_dialog import SettingsDialog
from ui.task_progress import ProgressPanel, ProgressPeek
from ui.update_status import UpdateStatusChip
from ui.theme import ACCENT, apply_application_theme, current_colors, load_theme, SYNTAX_LABELS
from ui.appearance_dialog import AppearanceDialog
from ui.quick_start import QuickStartDialog, should_show_guide
from ui.notice_dialog import NoticeDialog
from app.runtime.task_control import TaskController
from app import workflows


SUPPORTED_SUFFIXES = {
    ".py", ".java", ".js", ".ts", ".tsx", ".jsx", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".go", ".rs", ".kt", ".kts", ".json", ".yaml", ".yml", ".md",
}


class CompactFileTree(QTreeWidget):
    """紧凑的项目树，保留文件夹箭头和按扩展名着色的文件图标。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setIndentation(14)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.header().setStretchLastSection(True)
        self.setIconSize(QSize(16, 16))
        self.setUniformRowHeights(True)
        self.setHeaderHidden(True)
        self._expanded_before_filter = None
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)

    def items(self):
        def walk(item):
            yield item
            for index in range(item.childCount()):
                yield from walk(item.child(index))
        for index in range(self.topLevelItemCount()):
            yield from walk(self.topLevelItem(index))

    def filter_paths(self, text):
        query = text.strip().replace("\\", "/").casefold()
        if query and self._expanded_before_filter is None:
            self._expanded_before_filter = {
                item.data(0, Qt.ItemDataRole.UserRole) for item in self.items() if item.isExpanded()}
        if not query:
            for item in self.items():
                item.setHidden(False)
                if self._expanded_before_filter is not None:
                    item.setExpanded(item.data(0, Qt.ItemDataRole.UserRole) in self._expanded_before_filter)
            self._expanded_before_filter = None
            return
        root = self.topLevelItem(0)
        if root is None:
            return
        root_path = Path(root.data(0, Qt.ItemDataRole.UserRole))
        def visit(item):
            path = Path(item.data(0, Qt.ItemDataRole.UserRole))
            relative = path.relative_to(root_path).as_posix()
            matched = item is not root and query in relative.casefold()
            child_matches = [visit(item.child(i)) for i in range(item.childCount())]
            visible = matched or any(child_matches)
            item.setHidden(not visible)
            item.setExpanded(any(child_matches))
            return visible
        visit(root)

    def open_match(self):
        visible_files = [item for item in self.items()
                         if not item.isHidden() and Path(item.data(0, Qt.ItemDataRole.UserRole)).is_file()]
        current = self.currentItem()
        item = current if current in visible_files else next(iter(visible_files), None)
        if item is not None:
            self.setCurrentItem(item)
            self.scrollToItem(item)
            self.itemActivated.emit(item, 0)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            watched.clear()
            return True
        return super().eventFilter(watched, event)

    def _context_menu(self, position):
        item = self.itemAt(position)
        if item is None:
            return
        self.setCurrentItem(item)
        path = Path(item.data(0, Qt.ItemDataRole.UserRole))
        root = Path(self.topLevelItem(0).data(0, Qt.ItemDataRole.UserRole))
        menu = QMenu(self)
        if path.is_file():
            menu.addAction("打开文件", lambda: self.itemActivated.emit(item, 0))
        menu.addAction("复制相对路径", lambda: QApplication.clipboard().setText(path.relative_to(root).as_posix()))
        menu.addAction("复制完整路径", lambda: QApplication.clipboard().setText(str(path.absolute())))
        menu.addSeparator()
        menu.addAction("打开所在目录", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))))
        menu.exec(self.viewport().mapToGlobal(position))

def section_heading(text: str, icon_name: str) -> QWidget:
    """带小图标的区块标题，用于各面板顶部。"""
    holder = QWidget()
    holder.setObjectName("sectionHeading")
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(7)
    badge = QLabel()
    badge.setObjectName("sectionIcon")
    badge.setPixmap(icon(icon_name, ACCENT, 15).pixmap(15, 15))
    badge.setProperty("themeIcon", icon_name)
    badge.setFixedSize(15, 15)
    layout.addWidget(badge)
    label = QLabel(text)
    label.setObjectName("sectionTitle")
    layout.addWidget(label)
    return holder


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
        painter.fillRect(event.rect(), QColor(current_colors()["raised"]))
        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())
        number_format = self.fontMetrics()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                number = str(block_number + 1)
                painter.setPen(QColor(current_colors()["muted"]))
                painter.drawText(0, top, self.line_number_area.width() - 8, number_format.height(), Qt.AlignmentFlag.AlignRight, number)
            block = block.next()
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            block_number += 1


class CascadeSplitterHandle(QSplitterHandle):
    """只负责把拖动坐标交给级联分配器，实际尺寸在松开鼠标后应用。"""

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if event.button() == Qt.MouseButton.LeftButton:
            splitter = self.splitter()
            if hasattr(splitter, "begin_cascade_drag"):
                splitter.begin_cascade_drag(splitter.indexOf(self))
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API name
        splitter = self.splitter()
        if hasattr(splitter, "preview_cascade_drag") and event.buttons() & Qt.MouseButton.LeftButton:
            position = self.mapTo(splitter, event.position().toPoint()).x()
            splitter.preview_cascade_drag(position)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if event.button() == Qt.MouseButton.LeftButton:
            splitter = self.splitter()
            if hasattr(splitter, "finish_cascade_drag"):
                position = self.mapTo(splitter, event.position().toPoint()).x()
                splitter.finish_cascade_drag(position)
                event.accept()
                return
        super().mouseReleaseEvent(event)


class CascadeSplitter(QSplitter):
    """支持代码区到达最小宽度后继续级联压缩另一侧的水平分隔器。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        # 拖动时实时调整三栏内容，级联算法负责控制尺寸边界。
        self.setOpaqueResize(True)
        self._drag_index = 0
        self._drag_start_x = 0
        self._drag_start_sizes: list[int] = []
        self._drag_sizes: list[int] = []
        self.controller = None

    def createHandle(self) -> QSplitterHandle:  # noqa: N802 - Qt API name
        return CascadeSplitterHandle(self.orientation(), self)

    def begin_cascade_drag(self, index: int) -> None:
        self._drag_index = index
        self._drag_start_x = self.handle(index).pos().x()
        self._drag_start_sizes = list(self.sizes())
        self._drag_sizes = list(self._drag_start_sizes)

    def preview_cascade_drag(self, position: int) -> None:
        if not self._drag_start_sizes:
            return
        self._drag_sizes = self._sizes_for_drag(position - self._drag_start_x)
        # 实时应用尺寸，让代码区、目录区和问答区跟随鼠标同步重排。
        self.setSizes(self._drag_sizes)

    def finish_cascade_drag(self, position: int) -> None:
        if not self._drag_start_sizes:
            return
        self._drag_sizes = self._sizes_for_drag(position - self._drag_start_x)
        owner = self.controller
        if owner is not None and hasattr(owner, "apply_cascade_sizes"):
            owner.apply_cascade_sizes(self._drag_sizes)
        self._drag_start_sizes = []

    @staticmethod
    def _side_width(requested: int, minimum: int) -> int:
        # Leave a small deliberate overshoot beyond the minimum before collapsing.
        return 0 if requested <= minimum - 40 else max(minimum, requested)

    def _sizes_for_drag(self, delta: int) -> list[int]:
        """按拖动方向先压缩代码区，再级联压缩另一侧。"""
        sizes = list(self._drag_start_sizes)
        if len(sizes) != 3:
            return sizes
        minimums = self.controller.panel_minimum_widths() if self.controller else [0, 0, 0]
        left, code, right = sizes
        left_min, code_min, right_min = minimums
        if self._drag_index == 2:
            if delta < 0:  # 右侧边界向左：先压缩代码区，再压缩目录区
                amount = -delta
                code_used = min(amount, max(0, code - code_min))
                code -= code_used
                amount -= code_used
                left = self._side_width(left - amount, left_min) if left else 0
                right = sum(sizes) - left - code
            else:  # 向右直接压缩问答区，越过收起阈值后隐藏
                right = self._side_width(right - delta, right_min) if right else 0
                code = sum(sizes) - left - right
        elif self._drag_index == 1:
            if delta > 0:  # 左侧边界向右：先压缩代码区，再压缩问答区
                amount = delta
                code_used = min(amount, max(0, code - code_min))
                code -= code_used
                amount -= code_used
                right = self._side_width(right - amount, right_min) if right else 0
                left = sum(sizes) - code - right
            else:  # 向左直接压缩目录区，越过收起阈值后隐藏
                left = self._side_width(left + delta, left_min) if left else 0
                code = sum(sizes) - left - right
        return [max(0, int(left)), max(0, int(code)), max(0, int(right))]



class CodeLensWindow(QMainWindow):
    # 首次打开时三个工作区的默认宽度：项目区、代码区、问答区。
    DEFAULT_PANEL_SIZES = (290, 720, 450)
    MIN_PANEL_WIDTHS = (240, 480, 360)
    LAYOUT_SIZING_VERSION = 1
    MIN_WINDOW_WIDTH = 1280

    def __init__(self) -> None:
        super().__init__()
        self.settings = QSettings("ASTSystem", "CodeLens")
        self.project_root: Path | None = None
        app_data = application_data_dir()
        self.repository = Repository(app_data / "data" / DATABASE_FILENAME)
        try:
            migrate_model_settings(self.repository, self.settings)
        except Exception:
            QTimer.singleShot(0, lambda: QMessageBox.warning(
                self, "模型配置迁移", "模型配置迁移或旧配置清理未完成。请检查数据库和本机设置权限；未确认保存成功的配置不会从注册表删除。"))
        self.model_settings = ModelSettings(self.repository)
        self.project_service = ProjectService(self.repository, app_data)
        self.embedding_service = EmbeddingService()
        self.chat_service = ChatService()
        self.vector_service = VectorService(app_data, self.repository)
        self.current_version_id: str | None = None
        self.current_project_id: str | None = None
        self.current_conversation_id: str | None = None
        self._answer_busy = False
        self._pending_question_created_at: str | None = None
        self._embedding_progress_state = {"total": 0, "reused": 0, "generated": 0, "remaining": 0}
        self.tasks = TaskController(self)
        from ui.update_manager import UpdateManager
        self.updates = UpdateManager(self)
        self._closing = False
        self._guide_dialog: QuickStartDialog | None = None
        self.project_display_name = ""
        # 记录每个工作区被手动调整或隐藏前的宽度，重新显示时按原宽度还原。
        self._panel_widths: dict[int, int] = {}
        self._failed_version_id: str | None = None
        self._active_task: str | None = None
        self.setWindowTitle("CodeTrace")
        self.resize(1440, 900)
        # 三栏最小宽度之和需要一个足够的窗口宽度，避免启动时被迫隐藏侧栏。
        self.setMinimumSize(self.MIN_WINDOW_WIDTH, 680)
        self._task_actions = []
        self._build_menu()
        self._build_ui()
        self._apply_style()
        self._restore_layout()
        self.update_status.clicked.connect(self._on_update_status_clicked)
        self.updates.check_started.connect(self.update_status.set_checking)
        self.updates.check_finished.connect(self._on_update_check_finished)
        self.updates.busy_changed.connect(self._on_update_busy_changed)
        # 窗口完成首轮布局后再校正一次，避免旧的零宽度状态覆盖默认三栏。
        QTimer.singleShot(0, self._normalize_main_splitter_sizes)
        self.tasks.state_changed.connect(self._task_state_changed)
        self.tasks.event.connect(self._task_event)
        self.tasks.result.connect(self._task_result)
        self.tasks.shutdown_ready.connect(self.close)
        self.chat_panel.stop_requested.connect(self.cancel_current_task)
        self.chat_panel.conversation_activated.connect(self._on_conversation_activated)
        self.statusBar().showMessage("请选择一个项目目录开始")
        QTimer.singleShot(0, self._restore_last_project)
        QTimer.singleShot(0, lambda: self.updates.check(manual=False))

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu("项目")
        open_action = QAction("打开项目目录", self)
        open_action.setShortcut("Ctrl+O")
        open_action.setIcon(icon("folder", "#46566E"))
        open_action.triggered.connect(self.open_project)
        menu.addAction(open_action)
        zip_action = QAction("导入 ZIP 项目", self)
        zip_action.setIcon(icon("archive", "#46566E"))
        zip_action.triggered.connect(self.import_zip)
        menu.addAction(zip_action)
        project_history_action = QAction("项目历史", self)
        project_history_action.setIcon(icon("history", "#46566E"))
        project_history_action.triggered.connect(self.show_project_history)
        menu.addAction(project_history_action)
        self.close_project_action = QAction("关闭当前项目", self)
        self.close_project_action.setIcon(icon("close", "#46566E"))
        self.close_project_action.setEnabled(False)
        self.close_project_action.triggered.connect(self.close_current_project)
        menu.addAction(self.close_project_action)
        self._task_actions.append(project_history_action)
        vector_action = QAction("生成当前版本向量", self)
        vector_action.setIcon(icon("bolt", "#46566E"))
        vector_action.triggered.connect(self.start_embedding)
        menu.addAction(vector_action)
        rescan_action = QAction("重新扫描当前版本", self)
        self.rescan_action = rescan_action
        rescan_action.setEnabled(False)
        rescan_action.setIcon(icon("refresh", "#46566E"))
        rescan_action.triggered.connect(self.rescan_current_version)
        menu.addAction(rescan_action)
        history_action = QAction("查看版本历史", self)
        self.history_action = history_action
        history_action.setEnabled(False)
        history_action.setIcon(icon("layers", "#46566E"))
        history_action.triggered.connect(self.show_version_history)
        menu.addAction(history_action)
        menu.addSeparator()
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.close)
        menu.addAction(quit_action)
        settings_menu = self.menuBar().addMenu("设置")
        settings_action = QAction("模型与 API 配置", self)
        settings_action.setIcon(icon("sparkle", "#46566E"))
        settings_action.triggered.connect(self.open_settings)
        settings_menu.addAction(settings_action)
        self._task_actions.extend([open_action, zip_action, vector_action, settings_action])
        appearance_action = self.menuBar().addAction("外观与主题")
        appearance_action.triggered.connect(self.open_appearance)
        guide_action = self.menuBar().addAction("新手指南")
        guide_action.setShortcut("F1")
        guide_action.triggered.connect(self.open_guide)
        help_menu = self.menuBar().addMenu("帮助")
        self.update_action = QAction("检查更新", self)
        self.update_action.setIcon(icon("refresh", "#46566E"))
        self.update_action.triggered.connect(lambda: self.updates.check(manual=True))
        help_menu.addAction(self.update_action)
        from app.updates.release import VERSION
        help_menu.addAction("关于", lambda: QMessageBox.information(
            self, "关于 CodeTrace", f"CodeTrace {VERSION}\n结构化代码检索与可追溯问答\n更新站点：updates.uniquelu.cn"))

        self.header = AppHeader()
        self.header.panel_toggled.connect(self.toggle_panel)
        self.panel_buttons = self.header.panel_buttons
        self.project_label = self.header.project_label
        self.menuBar().setCornerWidget(self.header, Qt.Corner.TopRightCorner)

    def _build_ui(self) -> None:
        self.setStatusBar(QStatusBar(self))
        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 顶部品牌渐变条与状态栏右侧的状态点，都属于装饰性元素。
        accent = QFrame()
        accent.setObjectName("accentStrip")
        accent.setFixedHeight(3)
        outer.addWidget(accent)

        body = QWidget()
        body.setObjectName("workspace")
        root = QVBoxLayout(body)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(4)
        outer.addWidget(body, 1)

        self.status_dot = QLabel("● 就绪")
        self.status_dot.setObjectName("statusDot")
        # 更新状态条排在状态点左侧，检查中和检查结果都在同一位置反馈。
        self.update_status = UpdateStatusChip()
        self.update_status.hide()
        self.statusBar().addPermanentWidget(self.update_status)
        self.statusBar().addPermanentWidget(self.status_dot)

        self.content_host = QWidget()
        self.content_host.setObjectName("contentHost")
        content_layout = QVBoxLayout(self.content_host)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        self.main_splitter = CascadeSplitter(self.content_host)
        self.main_splitter.controller = self
        # 主分隔条采用实时重排，拖动时三个区域同步更新。
        self.main_splitter.setOpaqueResize(True)
        self.main_splitter.setObjectName("mainSplitter")
        self.panel_widgets = [
            self._build_project_panel(),
            self._build_code_panel(),
            self._build_chat_panel(),
        ]
        for widget in self.panel_widgets:
            self.main_splitter.addWidget(widget)
        # QSplitter 会将 stretch factor 与初始宽度相乘；统一为 1，
        # 才能按 setSizes 的三栏比例缩放，避免代码区被二次放大。
        for index, widget in enumerate(self.panel_widgets):
            self.main_splitter.setStretchFactor(index, 1)
            widget.setMinimumWidth(self.MIN_PANEL_WIDTHS[index])
        self.main_splitter.setCollapsible(0, True)
        self.main_splitter.setCollapsible(1, False)
        self.main_splitter.setCollapsible(2, True)
        self.main_splitter.setSizes(list(self.DEFAULT_PANEL_SIZES))
        self.main_splitter.splitterMoved.connect(self._on_splitter_moved)
        content_layout.addWidget(self.main_splitter)
        root.addWidget(self.content_host, 1)

        # 空状态和工作状态共用尺寸下限，内容切换不改变三栏分配。
        self._code_panel_min_width = self.MIN_PANEL_WIDTHS[1]
        self.panel_widgets[1].setMinimumWidth(self._code_panel_min_width)
        # Keep enough horizontal room for the answer text and evidence
        # explanations; the splitter can still be dragged wider or hidden.

        # 进度面板覆盖在三栏内容上方，不参与主布局高度计算。
        self.progress_panel = ProgressPanel(self.content_host)
        self.progress_peek = ProgressPeek(self.content_host)
        self.progress_panel.cancel_requested.connect(self.cancel_current_task)
        self.progress_panel.details_requested.connect(self.show_failed_files_for_current)
        self.progress_panel.collapse_requested.connect(self._on_progress_collapsed)
        self.progress_panel.expand_requested.connect(self._on_progress_expanded)
        self.progress_panel.resized.connect(self._set_progress_height)
        self.progress_peek.clicked_to_expand.connect(self._expand_progress_panel)
        self.content_host.installEventFilter(self)
        self._progress_height = 112
        self._position_progress_overlay()
        self.setCentralWidget(central)

    def eventFilter(self, watched, event):
        if watched is getattr(self, "content_host", None) and event.type() == QEvent.Type.Resize:
            self._position_progress_overlay()
        return super().eventFilter(watched, event)

    def _position_progress_overlay(self) -> None:
        if not hasattr(self, "content_host"):
            return
        # Keep the overlay inside the content host while allowing it to be
        # pulled almost over the entire three-column workspace.  It must not
        # be limited to the old 45% cap: users may need a full-height view of
        # long progress/error details without changing the splitter layout.
        margin = 8
        host = self.content_host
        max_height = max(64, host.height() - margin * 2)
        height = max(64, min(self._progress_height, max_height))
        width = max(240, host.width() - margin * 2)
        if self.progress_panel.isVisible():
            self.progress_panel.setGeometry(margin, max(0, host.height() - height - margin), width, height)
            self.progress_panel.raise_()
        peek_width = min(430, max(220, host.width() // 3))
        peek_height = 32
        self.progress_peek.setGeometry(margin, max(0, host.height() - peek_height - margin), peek_width, peek_height)
        self.progress_peek.raise_()

    def _set_progress_height(self, height: int) -> None:
        max_height = max(64, self.content_host.height() - 16)
        self._progress_height = max(64, min(int(height), max_height))
        self._position_progress_overlay()

    def _on_progress_collapsed(self) -> None:
        self._position_progress_overlay()
        if self.tasks.busy:
            self.progress_peek.show()
            self.progress_peek.raise_()

    def _on_progress_expanded(self) -> None:
        self.progress_peek.hide()
        self._position_progress_overlay()

    def _expand_progress_panel(self) -> None:
        self.progress_panel.expand()

    def _update_progress_peek(self, text: str) -> None:
        self.progress_peek.update_progress(text)
        if self.progress_panel.isVisible():
            self.progress_peek.hide()
        else:
            self.progress_peek.raise_()

    def _build_project_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        heading = QHBoxLayout()
        heading.addWidget(section_heading("项目文件", "folder"))
        heading.addStretch()
        layout.addLayout(heading)
        self.file_tree = CompactFileTree()
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.file_filter = QLineEdit()
        self.file_filter.setPlaceholderText("筛选文件名或路径")
        self.file_filter.setClearButtonEnabled(True)
        self.file_filter.setToolTip("输入文件名或相对路径；Enter 打开匹配文件，Esc 清除筛选")
        self.file_filter.textChanged.connect(self.file_tree.filter_paths)
        self.file_filter.returnPressed.connect(self.file_tree.open_match)
        self.file_filter.installEventFilter(self.file_tree)
        filter_row.addWidget(self.file_filter, 1)
        self.tree_toggle_button = QPushButton()
        self.tree_toggle_button.setObjectName("ghostButton")
        self.tree_toggle_button.setFixedSize(30, 28)
        self.tree_toggle_button.setStyleSheet("padding: 0;")
        self.tree_toggle_button.setIconSize(QSize(18, 18))
        self._sync_tree_toggle()
        self.tree_toggle_button.clicked.connect(self._toggle_tree_expansion)
        filter_row.addWidget(self.tree_toggle_button)
        layout.addLayout(filter_row)
        self.file_tree.itemExpanded.connect(self._sync_tree_toggle)
        self.file_tree.itemCollapsed.connect(self._sync_tree_toggle)
        self.file_filter.textChanged.connect(self._sync_tree_toggle)
        self.file_tree.itemClicked.connect(self.on_file_selected)
        self.file_tree.itemActivated.connect(self.on_file_selected)
        self.project_stack = QStackedWidget()
        self.project_empty = QWidget()
        empty_layout = QVBoxLayout(self.project_empty)
        empty_layout.addStretch()
        for text in ("尚未打开项目", "导入目录或 ZIP 后，\n在这里浏览项目文件。", "已有项目可从“项目历史”恢复。"):
            label = QLabel(text)
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setObjectName("mutedLabel")
            empty_layout.addWidget(label)
        empty_layout.addStretch()
        self.project_stack.addWidget(self.project_empty)
        self.project_stack.addWidget(self.file_tree)
        layout.addWidget(self.project_stack, 1)
        self.file_filter.hide()
        self.tree_toggle_button.hide()
        self.version_section = QWidget()
        version_layout = QVBoxLayout(self.version_section)
        version_layout.setContentsMargins(0, 0, 0, 0)
        version_layout.setSpacing(6)
        layout.addWidget(self.version_section)
        version_row = QHBoxLayout()
        version_row.setSpacing(6)
        version_row.addWidget(QLabel("版本"))
        version_row.addStretch()
        self.version_count_label = QLabel("共 0 个版本")
        self.version_count_label.setObjectName("mutedLabel")
        version_row.addWidget(self.version_count_label)
        self.rescan_button = QPushButton()
        self.rescan_button.setObjectName("ghostButton")
        self.rescan_button.setFixedSize(30, 28)
        self.rescan_button.setStyleSheet("padding: 0;")
        self.rescan_button.setIcon(icon("refresh", "#46566E", 15))
        self.rescan_button.setAccessibleName("重新扫描当前版本")
        self.rescan_button.clicked.connect(self.rescan_action.trigger)
        version_row.addWidget(self.rescan_button)
        version_layout.addLayout(version_row)
        self.version_selector = RoundedComboBox()
        self.version_selector.setObjectName("versionSelector")
        self.version_selector.setMinimumWidth(0)
        self.version_selector.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.version_selector.setPlaceholderText("请先导入项目")
        self.version_selector.setEnabled(False)
        self.version_selector.currentIndexChanged.connect(self.on_version_selected)
        self.version_selector.currentIndexChanged.connect(self._update_version_tooltip)
        version_layout.addWidget(self.version_selector)
        self._update_version_controls()
        return panel

    def _tree_fully_expanded(self) -> bool:
        directories = [item for item in self.file_tree.items()
                       if item.childCount() and not item.isHidden()]
        return bool(directories) and all(item.isExpanded() for item in directories)

    def _sync_tree_toggle(self, *_args) -> None:
        expanded = self._tree_fully_expanded()
        text = "收起全部目录" if expanded else "展开全部目录"
        self.tree_toggle_button.setIcon(icon("tree_collapse_all" if expanded else "tree_expand_all"))
        self.tree_toggle_button.setToolTip(text)
        self.tree_toggle_button.setAccessibleName(text)

    def _toggle_tree_expansion(self) -> None:
        if self._tree_fully_expanded():
            self.file_tree.collapseAll()
        else:
            self.file_tree.expandAll()
        self._sync_tree_toggle()

    def _build_code_panel(self) -> QWidget:
        # 使用垂直分隔条，让源码区域和代码块表格可以按需调整或折叠。
        panel = QWidget()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        bar = QHBoxLayout()
        self.file_icon_label = QLabel()
        self.file_icon_label.setFixedSize(18, 18)
        self.file_icon_label.hide()
        bar.addWidget(self.file_icon_label)
        self.file_title = QLabel("代码预览")
        self.file_title.setObjectName("sectionTitle")
        bar.addWidget(self.file_title)
        bar.addStretch()
        self.vector_status_label = QLabel("向量：未生成")
        self.vector_status_label.setObjectName("mutedLabel")
        bar.addWidget(self.vector_status_label)
        self.embed_button = QPushButton("生成向量")
        self.embed_button.setIcon(icon("bolt", "#FFFFFF", 15))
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
        self.chunk_table.setHorizontalHeaderLabels(["文件路径", "语言", "节点", "函数/类名", "起始行", "结束行", "分块方式", "相似度"])
        self.chunk_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.chunk_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.chunk_table.setSortingEnabled(True)
        self.chunk_table.setAlternatingRowColors(True)
        self.chunk_table.verticalHeader().setDefaultSectionSize(26)
        header = self.chunk_table.horizontalHeader()
        # 窄面板下给每列保留可读宽度，宁可横向滚动，也不把表头压成省略号。
        header.setMinimumSectionSize(80)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 80), (2, 88), (4, 80), (5, 80), (6, 104), (7, 96)):
            self.chunk_table.setColumnWidth(column, width)
        self.chunk_table.itemSelectionChanged.connect(self.on_chunk_selected)
        self.chunk_table.horizontalHeader().sectionClicked.connect(self._chunk_header_clicked)
        self._chunk_page_size = 200
        self._chunk_page = 0
        self._chunk_total = 0
        self._chunk_version_id = None
        self._chunk_paged = False
        self._chunk_sort_key = "relative_path"
        self._chunk_sort_desc = False
        self._temporary_confidence_scores: dict[str, float] = {}
        self._temporary_score_mode = ""

        chunk_panel = QWidget()
        chunk_panel.setObjectName("chunkPanel")
        chunk_panel.setMinimumHeight(0)
        chunk_layout = QVBoxLayout(chunk_panel)
        chunk_layout.setContentsMargins(0, 4, 0, 0)
        chunk_layout.setSpacing(6)
        chunk_bar = QHBoxLayout()
        chunk_bar.addWidget(section_heading("代码块", "layers"))
        chunk_hint = QLabel("单击行定位源码，单击表头排序")
        chunk_hint.setObjectName("mutedLabel")
        chunk_bar.addWidget(chunk_hint)
        chunk_bar.addStretch()
        self.chunk_count_label = QLabel("")
        self.chunk_count_label.setObjectName("mutedLabel")
        chunk_bar.addWidget(self.chunk_count_label)
        self.chunk_filter = QLineEdit()
        self.chunk_filter.setPlaceholderText("过滤：路径 / 语言 / 节点 / 符号")
        self.chunk_filter.setClearButtonEnabled(True)
        self.chunk_filter.setMinimumWidth(120)
        self.chunk_filter.setMaximumWidth(230)
        self.chunk_filter.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.chunk_filter.textChanged.connect(self._apply_chunk_filter)
        chunk_bar.addWidget(self.chunk_filter)
        self.chunk_prev_button = QPushButton("上一页")
        self.chunk_prev_button.setObjectName("ghostButton")
        self.chunk_prev_button.clicked.connect(lambda: self._change_chunk_page(-1))
        chunk_bar.addWidget(self.chunk_prev_button)
        self.chunk_page_label = QLabel("")
        self.chunk_page_label.setObjectName("mutedLabel")
        chunk_bar.addWidget(self.chunk_page_label)
        self.chunk_next_button = QPushButton("下一页")
        self.chunk_next_button.setObjectName("ghostButton")
        self.chunk_next_button.clicked.connect(lambda: self._change_chunk_page(1))
        chunk_bar.addWidget(self.chunk_next_button)
        chunk_layout.addLayout(chunk_bar)
        chunk_layout.addWidget(self.chunk_table, 1)
        if not self._chunk_paged:
            self._apply_chunk_filter()

        self.code_splitter = QSplitter(Qt.Orientation.Vertical)
        self.code_splitter.setObjectName("codeSplitter")
        self.code_splitter.setHandleWidth(8)
        self.code_splitter.setChildrenCollapsible(False)
        self.code_splitter.addWidget(self.code_view)
        self.code_splitter.addWidget(chunk_panel)
        self.chunk_panel = chunk_panel
        self._chunk_panel_expanded_height = 180
        self.code_splitter.splitterMoved.connect(self._sync_code_chunk_button)
        self.code_splitter.handle(1).setToolTip("上下拖动调整代码块表格；也可用顶部代码块图标收起或展开")
        self.code_splitter.setStretchFactor(0, 3)
        self.code_splitter.setStretchFactor(1, 1)
        self.code_splitter.setCollapsible(0, False)
        self.code_splitter.setCollapsible(1, True)
        # 代码块结果保留为可展开的追溯证据，默认折叠，主视图优先展示源码。
        self.code_splitter.setSizes([760, 24])
        self.code_stack = QStackedWidget()
        self.code_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.code_stack.setMinimumWidth(0)
        self.code_empty = QWidget()
        empty_layout = QVBoxLayout(self.code_empty)
        empty_layout.setContentsMargins(24, 24, 24, 24)
        empty_layout.setSpacing(12)
        empty_layout.addStretch()
        title = QLabel("从一个项目开始")
        title.setObjectName("emptyStateTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(title)
        description = QLabel("导入源码，浏览代码结构，再用自然语言检索与提问。\n也可以从项目历史继续上次的工作。")
        description.setWordWrap(True)
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        description.setObjectName("mutedLabel")
        empty_layout.addWidget(description)
        self.empty_project_buttons = []
        for text, icon_name, callback in (("打开项目目录", "folder", self.open_project),
                                          ("导入 ZIP 项目", "archive", self.import_zip),
                                          ("项目历史", "history", self.show_project_history)):
            button = QPushButton(text)
            button.setIcon(icon(icon_name, "#FFFFFF" if icon_name == "folder" else "#46566E"))
            if icon_name != "folder":
                button.setObjectName("ghostButton")
            button.setMinimumWidth(210)
            button.clicked.connect(callback)
            self.empty_project_buttons.append(button)
            empty_layout.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)
        hint = QLabel("支持 Python、Java、JavaScript、TypeScript\n无需配置模型即可先浏览源码 · F1 查看新手指南")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setObjectName("mutedLabel")
        empty_layout.addWidget(hint)
        empty_layout.addStretch()
        self.code_stack.addWidget(self.code_empty)
        self.code_stack.addWidget(self.code_splitter)
        layout.addWidget(self.code_stack, 1)
        for widget in (self.vector_status_label, self.embed_button, self.location_label):
            widget.hide()
        return panel

    def _build_chat_panel(self) -> QWidget:
        # 问答区由独立组件实现：气泡消息、Markdown 回答和可点击证据卡片。
        self.chat_panel = ChatPanel()
        self.chat_panel.set_chat_model(self.model_settings.value("chat/model", "").strip())
        self.chat_panel.ask_requested.connect(self.ask_question)
        self.chat_panel.clear_requested.connect(self.clear_chat)
        self.chat_panel.new_conversation_requested.connect(self._on_new_conversation)
        self.chat_panel.message_delete_requested.connect(self._delete_chat_question)
        self.chat_panel.evidence_activated.connect(self.on_evidence_activated)
        self.chat_panel.reset_hint("", project_ready=False)
        return self.chat_panel

    def _apply_style(self) -> None:
        self._apply_theme(load_theme(self.settings))

    def _apply_theme(self, theme) -> None:
        apply_application_theme(QApplication.instance(), theme)
        colors = current_colors()
        self.highlighter.set_theme(HighlightTheme(**{key: colors[key] for key in SYNTAX_LABELS}))
        self.code_view.line_number_area.update()

    def open_appearance(self) -> None:
        AppearanceDialog(self.settings, self._apply_theme, self).exec()

    def toggle_panel(self, index: int, visible: bool) -> None:
        """按顶部开关控制项目文件区、代码块列表或问答区。"""
        if index == 1:
            self._toggle_code_chunks(visible)
            return
        if index not in (0, 2):
            return
        widget = self.panel_widgets[index]
        if widget.isVisible() == visible:
            return
        if not visible:
            self._remember_panel_width(index)
        widget.setVisible(visible)
        if visible:
            self._restore_panel_width(index)

    def _toggle_code_chunks(self, visible: bool) -> None:
        sizes = self.code_splitter.sizes()
        expanded = len(sizes) == 2 and sizes[1] > 0
        if expanded == visible:
            self._sync_code_chunk_button()
            return

        total = sum(sizes) or self.code_splitter.height() or 680
        if visible:
            target = min(
                max(self._chunk_panel_expanded_height, 120),
                max(total - 180, 80),
            )
            self.code_splitter.setSizes([max(1, total - target), target])
        else:
            if len(sizes) == 2 and sizes[1] >= 64:
                self._chunk_panel_expanded_height = sizes[1]
            self.code_splitter.setSizes([total, 0])
        self._sync_code_chunk_button()

    def _sync_code_chunk_button(self, *_args) -> None:
        sizes = self.code_splitter.sizes()
        if len(sizes) != 2:
            return
        expanded = sizes[1] > 0
        if expanded and sizes[1] >= 64:
            self._chunk_panel_expanded_height = sizes[1]
        self.header.set_panel_state(1, expanded)

    def panel_minimum_widths(self) -> list[int]:
        """返回当前三栏的有效最小宽度，代码区始终保留可用宽度。"""
        minimums = []
        for index, widget in enumerate(self.panel_widgets):
            if index == 1:
                minimums.append(self._code_panel_min_width)
            else:
                minimums.append(max(widget.minimumWidth(), widget.minimumSizeHint().width()))
        return minimums

    def apply_cascade_sizes(self, sizes: list[int]) -> None:
        """在分隔条松开后应用级联结果，并在必要时隐藏侧栏。"""
        if len(sizes) != 3:
            return
        final_sizes = [max(0, int(size)) for size in sizes]
        # 侧栏达到零宽度后才隐藏，避免拖动过程中控件突然消失。
        for index in (0, 2):
            if final_sizes[index] <= 0:
                start = self.main_splitter._drag_start_sizes
                if len(start) == 3 and start[index] > 0:
                    self._panel_widths[index] = start[index]
                else:
                    self._remember_panel_width(index)
                self.panel_widgets[index].setVisible(False)
                self.header.set_panel_state(index, False)
                final_sizes[index] = 0
        self.panel_widgets[1].setVisible(True)
        self.main_splitter.setSizes(final_sizes)
        self._normalize_main_splitter_sizes()
        self._on_splitter_moved(0, 0)
        self._save_layout()

    def _normalize_main_splitter_sizes(self) -> None:
        """按当前可见面板和最小宽度修正旧状态或窗口缩放造成的非法尺寸。"""
        sizes = list(self.main_splitter.sizes())
        if len(sizes) != 3:
            return
        visible = [widget.isVisible() for widget in self.panel_widgets]
        minimums = self.panel_minimum_widths()
        total = sum(sizes)
        if total <= 0:
            return
        for index in (0, 2):
            if not visible[index]:
                sizes[index] = 0
        # 旧状态可能把侧栏保存成 0，但当前启动要求三栏可见。
        # 先从代码区让出侧栏缺少的最小宽度，再处理代码区自身的最小宽度。
        for index in (0, 2):
            if visible[index] and sizes[index] < minimums[index]:
                deficit = minimums[index] - sizes[index]
                sizes[index] = minimums[index]
                sizes[1] -= deficit
        if visible[1] and sizes[1] < minimums[1]:
            deficit = minimums[1] - sizes[1]
            for index in (0, 2):
                surplus = max(0, sizes[index] - (minimums[index] if visible[index] else 0))
                used = min(deficit, surplus)
                sizes[index] -= used
                deficit -= used
            sizes[1] = minimums[1] if deficit == 0 else max(0, sizes[1] + (minimums[1] - sizes[1] - deficit))
        current = sum(sizes)
        if current < total:
            sizes[1] += total - current
        elif current > total:
            # 空间确实不足时优先隐藏右侧栏，保留目录区和代码区的最小宽度。
            if visible[2] and sum(minimums) > total:
                self.panel_widgets[2].setVisible(False)
                self.header.set_panel_state(2, False)
                sizes[2] = 0
                current = sum(sizes)
            if current > total:
                sizes[1] = max(0, sizes[1] - (current - total))
        self.main_splitter.setSizes(sizes)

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
        minimums = self.panel_minimum_widths()
        # Reserve the other panes' minimums before distributing spare space.
        # Proportional allocation of their entire widths lets Qt clamp the code pane
        # afterwards and steal width back from the side pane being restored.
        available = max(0, total - sum(minimums[i] for i in others))
        target = min(max(int(self._panel_widths.get(index) or fallback), minimums[index]), available)
        spare = max(0, total - target - sum(minimums[i] for i in others))
        weights = {i: max(0, sizes[i] - minimums[i]) for i in others}
        weight_total = sum(weights.values())
        new_sizes = list(sizes)
        remaining = spare
        for i in others[:-1]:
            extra = int(spare * weights[i] / weight_total) if weight_total else 0
            new_sizes[i] = minimums[i] + extra
            remaining -= extra
        new_sizes[others[-1]] = minimums[others[-1]] + remaining
        new_sizes[index] = target
        self.main_splitter.setSizes(new_sizes)
        self._normalize_main_splitter_sizes()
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
        self.settings.setValue("layout/sizing_version", self.LAYOUT_SIZING_VERSION)
        self.settings.sync()

    def _restore_layout(self) -> None:
        geometry = self.settings.value("layout/geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        if self.width() < self.MIN_WINDOW_WIDTH:
            self.resize(self.MIN_WINDOW_WIDTH, max(self.height(), 680))
        # 每次启动先展示完整三栏。用户可以在当前会话中隐藏侧栏，
        # 但旧版本保存的隐藏状态不能导致下次启动只剩代码区。
        for index, widget in enumerate(self.panel_widgets):
            self.header.set_panel_state(index, True)
            widget.setVisible(True)
        state = self.settings.value("layout/main_splitter")
        sizing_version = self.settings.value("layout/sizing_version", 0, type=int)
        if state is not None and sizing_version == self.LAYOUT_SIZING_VERSION:
            self.main_splitter.restoreState(state)
        else:
            # 一次性修正旧空状态保存的失衡尺寸，后续继续保留用户拖动结果。
            self.main_splitter.setSizes(list(self.DEFAULT_PANEL_SIZES))
        self.main_splitter.setOpaqueResize(True)
        restored_sizes = self.main_splitter.sizes()
        if len(restored_sizes) == 3 and restored_sizes[0] <= 0 and restored_sizes[2] <= 0:
            self.main_splitter.setSizes(list(self.DEFAULT_PANEL_SIZES))
        code_state = self.settings.value("layout/code_splitter")
        if code_state is not None:
            self.code_splitter.restoreState(code_state)
        self._sync_code_chunk_button()
        self._normalize_main_splitter_sizes()
        self._on_splitter_moved(0, 0)

    def closeEvent(self, event) -> None:
        if self.updates.jobs.busy:
            event.ignore()
            self._closing = True
            self.updates.jobs.shutdown()
            return
        if self.tasks.busy:
            event.ignore()
            self._closing = True
            self.tasks.shutdown()
            self.statusBar().showMessage("正在停止任务并安全退出，请稍候…")
            return
        self._closing = True
        # 顶层 QDialog 不会随父窗口 close 自动关闭；先结束其模态循环。
        for dialog in self.findChildren(QDialog):
            if dialog.isVisible():
                # Entire-app shutdown must end even the guide's modal loop; this
                # does not mark it completed or enable its ordinary close button.
                QDialog.done(dialog, QDialog.DialogCode.Rejected)
        self._save_layout()
        super().closeEvent(event)

    def _on_update_check_finished(self, state: str, value: str) -> None:
        """把检查结果统一落到状态栏；窗口正在关闭时不再改动界面。"""
        if self._closing:
            return
        if state == "latest":
            self.update_status.set_latest(value)
        elif state == "available":
            self.update_status.set_available(value)
        elif state == "ignored":
            self.update_status.set_ignored(value)
        elif state == "ready":
            self.update_status.set_ready(value)
        elif state == "failed":
            self.update_status.set_error(value)

    def _on_update_busy_changed(self, busy: bool) -> None:
        # 检查期间禁用菜单入口，避免重复点击叠加后台任务。
        self.update_action.setEnabled(not busy)
        self.update_action.setText("正在检查更新…" if busy else "检查更新")

    def _on_update_status_clicked(self) -> None:
        state = self.update_status.state
        if state == "available":
            self.updates.open_offer()
        elif state in ("error", "latest"):
            self.updates.check(manual=True)

    def open_project(self) -> None:
        if not self.tasks.available:
            return
        path = QFileDialog.getExistingDirectory(self, "选择项目目录")
        if path:
            self._start_import("directory", Path(path))

    def import_zip(self) -> None:
        if not self.tasks.available:
            return
        path, _ = QFileDialog.getOpenFileName(self, "导入 ZIP 项目", "", "ZIP 文件 (*.zip)")
        if path:
            self._start_import("zip", Path(path))

    def _start_import(self, source_type: str, path: Path) -> None:
        if not self.tasks.available:
            return
        titles = {"zip": "正在导入 ZIP 项目", "rescan": "正在重新扫描当前版本"}
        self.progress_panel.start(titles.get(source_type, "正在导入项目目录"))
        self.statusBar().showMessage("准备导入项目…")
        self.tasks.start("import", lambda token, emit: workflows.import_project(self.project_service, source_type, path, token, emit))

    def _import_progress(self, stage: str, current: int, total: int) -> None:
        """在主线程更新进度面板和状态文字。"""
        self.progress_panel.update_progress(stage, current, total)
        self._update_progress_peek(f"{stage} {current}/{total}" if total > 0 else f"{stage} {current}")
        self.statusBar().showMessage(
            f"{stage}：{current}/{total}" if total > 0 else f"{stage}：已处理 {current} 个文件"
        )

    def _import_finished(self, version) -> None:
        # 导入完成后刷新项目树、版本标签和 SQLite 中的代码块列表。
        self.current_version_id = version.version_id
        self.current_project_id = version.project_id
        self.load_project(version.root, version.project_name)
        self.populate_chunks(version.version_id)
        self.header.set_project(f"{version.project_name} · v{version.version_number}")
        self._populate_version_selector(version.project_id, version.version_id)
        # 重新打开内容未变的项目会复用原版本，此时应恢复该版本的历史问答。
        self._restore_conversation()
        self.refresh_vector_status()
        self.repository.record_project_opened(version.project_id, version.version_id,
                                              datetime.now(timezone.utc).isoformat())
        status = f"导入完成：{version.file_count} 个文件，{version.chunk_count} 个代码块，跳过 {version.skipped_count} 个，失败 {version.failed_count} 个"
        self.statusBar().showMessage(status)
        # 失败文件不再弹窗打断流程，改为在进度面板上给出入口。
        self._failed_version_id = version.version_id if version.failed_count else None
        self.progress_panel.finish(status, failed_count=version.failed_count)

    def _import_failed(self, message: str) -> None:
        self.progress_panel.fail(f"导入失败：{message}")
        if not self._closing:
            QMessageBox.critical(self, "导入失败", message)
        self.statusBar().showMessage("项目导入失败")

    def _import_cancelled(self, message: str) -> None:
        self.progress_panel.cancel_done(message)
        self.statusBar().showMessage("导入已停止")

    def _task_state_changed(self) -> None:
        busy = not self.tasks.available
        self._active_task = self.tasks.kind
        self._answer_busy = self.tasks.busy and self.tasks.kind == "answer"
        for action in self._task_actions:
            action.setEnabled(not busy)
        for button in self.empty_project_buttons:
            button.setEnabled(not busy)
        self.embed_button.setEnabled(not busy)
        self._update_version_controls()
        self.chat_panel.set_task_state(self.tasks.kind, self.tasks.state, busy)
        stopping = self.tasks.state in {"stopping", "exiting"}
        self.progress_panel.cancel_button.setEnabled(busy and not stopping)
        text = "● 正在退出" if self.tasks.state == "exiting" else "● 正在停止" if stopping else "● 运行中" if busy else "● 就绪"
        self.status_dot.setText(text)
        self.status_dot.setProperty("busy", busy)
        self.status_dot.style().unpolish(self.status_dot)
        self.status_dot.style().polish(self.status_dot)

    def _task_event(self, kind, name, payload):
        if name == "text" and kind == "answer":
            self._answer_delta(payload)
        elif name == "progress" and kind == "import":
            self._import_progress(*payload)
        elif name == "progress" and kind == "embedding":
            self._embedding_progress(payload)
        elif name == "stage" and kind == "answer":
            self.chat_panel.update_stage(payload)
            self.statusBar().showMessage(payload)

    def _task_result(self, kind, status, payload):
        if kind == "connection":
            return  # 设置对话框负责展示连接测试结果。
        handlers = {
            "import": (self._import_finished, self._import_failed, self._import_cancelled),
            "embedding": (self._embedding_finished, self._embedding_failed, self._embedding_cancelled),
            "answer": (self._answer_finished, self._answer_failed, self._answer_cancelled),
            "search": (self._search_finished, self._search_failed, self._search_cancelled),
        }
        handlers[kind][{"success": 0, "failed": 1, "cancelled": 2}[status]](payload)

    def cancel_current_task(self) -> None:
        if self.tasks.kind == "answer":
            self.chat_panel._flush_stream()
        self.tasks.cancel()
        if self.tasks.busy:
            self.statusBar().showMessage("正在停止任务…")

    def show_failed_files_for_current(self) -> None:
        version_id = self._failed_version_id or self.current_version_id
        if version_id:
            self.show_failed_files(version_id)

    def _populate_version_selector(self, project_id: str, selected_version_id: str) -> None:
        """展示一个项目的所有版本，避免重新导入后旧版本不可访问。"""
        self.version_selector.blockSignals(True)
        self.version_selector.clear()
        versions = list(self.repository.list_versions(project_id))
        latest = max((version["version_number"] for version in versions), default=None)
        for version in versions:
            imported_at = str(version["imported_at"])
            try:
                imported = datetime.fromisoformat(imported_at.replace("Z", "+00:00")).astimezone()
                date = imported.strftime("%Y-%m-%d")
                full_time = imported.strftime("%Y-%m-%d %H:%M:%S %z")
            except ValueError:
                date, full_time = imported_at[:10], imported_at
            label = f"v{version['version_number']} · {date}"
            if version["version_number"] == latest:
                label += " · 最新"
            self.version_selector.addItem(label, version["version_id"])
            self.version_selector.setItemData(self.version_selector.count() - 1,
                f"v{version['version_number']}\n完整导入时间：{full_time}", Qt.ItemDataRole.ToolTipRole)
        selected_index = self.version_selector.findData(selected_version_id)
        if selected_index >= 0:
            self.version_selector.setCurrentIndex(selected_index)
        self.version_selector.blockSignals(False)
        self.version_count_label.setText(f"共 {len(versions)} 个版本")
        self._update_version_tooltip()
        self._update_version_controls()

    def _update_version_tooltip(self, *_args) -> None:
        self.version_selector.setToolTip(
            self.version_selector.currentData(Qt.ItemDataRole.ToolTipRole) or "请先导入项目")

    def _update_version_controls(self) -> None:
        enabled = self.tasks.available and bool(self.current_version_id)
        self.version_selector.setEnabled(enabled)
        self.rescan_button.setEnabled(enabled)
        reason = ""
        if not self.current_version_id:
            reason = "请先导入或打开项目"
        elif not self.tasks.available:
            reason = "请等待当前任务结束"
        tooltip = f"重新扫描当前版本：{reason}" if reason else "重新扫描当前版本"
        self.rescan_button.setToolTip(tooltip)
        self.rescan_action.setToolTip(tooltip)
        self.rescan_action.setStatusTip(tooltip)
        self.close_project_action.setEnabled(enabled)
        self.rescan_action.setEnabled(enabled)
        self.history_action.setEnabled(self.tasks.available and bool(self.current_project_id))

    def on_version_selected(self, _index: int) -> None:
        if not self.tasks.available:
            self.version_selector.setCurrentIndex(self.version_selector.findData(self.current_version_id))
            return
        version_id = self.version_selector.currentData()
        if not version_id or version_id == self.current_version_id:
            return
        if not self._open_saved_version(str(version_id)):
            self.version_selector.blockSignals(True)
            self.version_selector.setCurrentIndex(self.version_selector.findData(self.current_version_id))
            self.version_selector.blockSignals(False)

    def close_current_project(self) -> None:
        if not self.tasks.available or not self.current_version_id:
            return
        try:
            self.repository.clear_last_opened_version()
        except Exception as exc:
            QMessageBox.warning(self, "关闭项目失败", f"无法保存关闭状态：{exc}")
            return
        self.current_version_id = None
        self.current_project_id = None
        self.project_root = None
        self.project_display_name = ""
        self._failed_version_id = None
        self._chunk_paged = False
        self._chunk_version_id = None
        self._chunk_page = 0
        self._chunk_total = 0
        self.file_filter.clear()
        self.file_tree._expanded_before_filter = None
        self.file_tree.clear()
        self._sync_tree_toggle()
        self.version_selector.blockSignals(True)
        self.version_selector.clear()
        self.version_selector.blockSignals(False)
        self.version_count_label.setText("共 0 个版本")
        self._update_version_tooltip()
        self.code_view.clear()
        self.file_title.setText("代码预览")
        self.file_icon_label.hide()
        self.location_label.setText("未选择文件")
        self.highlighter.set_language("python")
        self.chunk_table.setRowCount(0)
        self.chunk_filter.clear()
        self._clear_temporary_confidence()
        self.chunk_count_label.setText("暂无代码块")
        self.chunk_page_label.clear()
        self.chunk_prev_button.setEnabled(False)
        self.chunk_next_button.setEnabled(False)
        self.header.set_project("")
        self.project_stack.setCurrentWidget(self.project_empty)
        self.code_stack.setCurrentWidget(self.code_empty)
        for widget in (self.file_filter, self.tree_toggle_button,
                       self.vector_status_label, self.embed_button, self.location_label):
            widget.hide()
        self._start_new_conversation()
        self.refresh_vector_status()
        self._update_version_controls()
        self.progress_panel.hide()
        self.progress_peek.hide()
        self.statusBar().showMessage("已关闭当前项目。可从项目历史重新打开，原始文件和已保存数据均保留。")

    def show_project_history(self) -> None:
        if not self.tasks.available:
            return
        from ui.project_history import ProjectHistoryDialog
        ProjectHistoryDialog(self.repository, self._open_saved_version, self,
                             relocate_project=self._relocate_history_project).exec()

    def _restore_last_project(self) -> None:
        version = self.repository.last_opened_version()
        if version is None:
            if not self.repository.list_project_history():
                self.statusBar().showMessage(self.repository.project_history_empty_message())
            else:
                self.statusBar().showMessage("未记录上次成功打开的版本，请从“项目 → 项目历史”选择项目，或重新导入。")
            self.maybe_show_guide()
            return
        root = Path(version["workspace_path"])
        availability = project_availability(version)
        if availability["available"]:
            if self._open_saved_version(version["version_id"]):
                self.statusBar().showMessage(f"已恢复项目：{version['project_name']} · v{version['version_number']}")
            self.maybe_show_guide()
            return
        self.statusBar().showMessage(availability["availability"] + f"：{root}")
        from ui.project_history import ProjectHistoryDialog
        ProjectHistoryDialog(
            self.repository, self._open_saved_version, self,
            relocate_project=self._relocate_history_project,
            notice=(f"无法恢复上次打开的项目“{version['project_name']}” · v{version['version_number']}。\n"
                    f"{availability['availability_detail']}\n也可以从历史列表选择其他可用项目。"),
            selected_project_id=version["project_id"],
        ).exec()

    def _relocate_history_project(self, row: dict) -> bool:
        if not self.tasks.available:
            return False
        source_type = row.get("source_type", "directory")
        if source_type == "zip":
            path, _ = QFileDialog.getOpenFileName(self, f"重新导入 ZIP：{row['name']}",
                                                row.get("source_path", ""), "ZIP 文件 (*.zip)")
        else:
            path = QFileDialog.getExistingDirectory(self, f"重新定位项目：{row['name']}")
        if not path:
            return False
        # 按实际源码重新导入，避免将旧版本证据或向量绑定到内容不同的目录。
        availability = project_availability({"status": "ready", "source_type": "directory",
                                             "workspace_path": path}) if source_type == "directory" else None
        if availability and not availability["available"]:
            QMessageBox.warning(self, "无法重新定位", availability["availability_detail"])
            return False
        self._start_import(source_type, Path(path))
        return self.tasks.busy

    def _open_saved_version(self, version_id: str) -> bool:
        if not self.tasks.available:
            return False
        version = self.repository.version_details(str(version_id))
        if not version or version["status"] != "ready":
            QMessageBox.warning(self, "无法打开项目", "找不到可用的项目版本，请重新导入项目。")
            return False
        root = Path(version["workspace_path"])
        availability = project_availability(version)
        if not availability["available"]:
            QMessageBox.warning(self, "无法打开项目", availability["availability_detail"])
            return False
        self.current_version_id = str(version["version_id"])
        self.current_project_id = str(version["project_id"])
        self.load_project(root, str(version["project_name"]))
        self.populate_chunks(self.current_version_id)
        self._populate_version_selector(self.current_project_id, self.current_version_id)
        self.header.set_project(f"{version['project_name']} · v{version['version_number']}")
        self._restore_conversation()
        self.refresh_vector_status()
        self.repository.record_project_opened(self.current_project_id, self.current_version_id,
                                              datetime.now(timezone.utc).isoformat())
        self.statusBar().showMessage(f"已切换到 v{version['version_number']}")
        return True

    def rescan_current_version(self) -> None:
        if not self.tasks.available:
            return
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
        self._clear_temporary_confidence()
        self._chunk_paged = True
        self._chunk_version_id = version_id
        self._chunk_page = 0
        self._chunk_sort_key = "relative_path"
        self._chunk_sort_desc = False
        self._refresh_chunk_page()

    @staticmethod
    def _chunk_records(rows) -> list[dict]:
        return [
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
        ]

    def _refresh_chunk_page(self) -> None:
        if not self._chunk_paged or not self._chunk_version_id:
            return
        keyword = self.chunk_filter.text().strip()
        self._chunk_total = self.repository.count_chunks(self._chunk_version_id, keyword)
        page_count = max(1, (self._chunk_total + self._chunk_page_size - 1) // self._chunk_page_size)
        self._chunk_page = max(0, min(self._chunk_page, page_count - 1))
        rows = self.repository.list_chunks_page(
            self._chunk_version_id, self._chunk_page * self._chunk_page_size,
            self._chunk_page_size, keyword, self._chunk_sort_key, self._chunk_sort_desc,
        )
        self._fill_chunk_table(self._chunk_records(rows))
        start = self._chunk_page * self._chunk_page_size + 1 if self._chunk_total else 0
        end = min((self._chunk_page + 1) * self._chunk_page_size, self._chunk_total)
        page_text = f"第 {self._chunk_page + 1}/{page_count} 页" if self._chunk_total else "无结果"
        self.chunk_page_label.setText(page_text)
        self.chunk_prev_button.setEnabled(self._chunk_page > 0)
        self.chunk_next_button.setEnabled(self._chunk_page + 1 < page_count)
        self.chunk_count_label.setText(f"显示 {start}-{end} / {self._chunk_total} 个代码块" if self._chunk_total else "暂无代码块")

    def _change_chunk_page(self, delta: int) -> None:
        if not self._chunk_paged:
            return
        self._chunk_page += delta
        self._refresh_chunk_page()

    def _chunk_header_clicked(self, column: int) -> None:
        if not self._chunk_paged or column > 6:
            return
        keys = ("relative_path", "language", "node_type", "symbol_name", "start_line", "end_line", "parse_mode")
        key = keys[column]
        if self._chunk_sort_key == key:
            self._chunk_sort_desc = not self._chunk_sort_desc
        else:
            self._chunk_sort_key, self._chunk_sort_desc = key, False
        self._chunk_page = 0
        self._refresh_chunk_page()

    def _embedding_config(self) -> dict[str, str]:
        """读取本机 Embedding 配置，不从项目文件读取密钥。"""
        base_url = self.model_settings.value("embedding/url", "").strip()
        return {
            "api_key": self.model_settings.value("embedding/key", "").strip(),
            "base_url": base_url,
            "model": self.model_settings.value("embedding/model", "text-embedding-v4"),
            "dimensions": self.model_settings.value("embedding/dimensions", "1024"),
            "batch_size": self.model_settings.value("embedding/batch_size", "10"),
        }

    def maybe_show_guide(self) -> None:
        if should_show_guide(self.settings):
            self.open_guide()

    def open_guide(self) -> None:
        if self._guide_dialog is None:
            self._guide_dialog = QuickStartDialog(self.settings, self._guide_state, self)
            self._guide_dialog.action_requested.connect(self._guide_action)
        self._guide_dialog.show()
        self._guide_dialog.raise_()
        self._guide_dialog.activateWindow()
        self._guide_dialog.refresh_state()

    def _guide_state(self) -> dict[str, bool]:
        embedding = self._embedding_config()
        chat = self._chat_config()
        ready = False
        if self.current_version_id:
            try:
                index = self.repository.find_ready_vector_index(
                    self.current_version_id, embedding["model"], int(embedding["dimensions"]),
                )
                ready = bool(index and Path(index["index_path"]).is_file())
            except ValueError:
                pass
        return {
            "project": bool(self.current_version_id),
            "embedding": all(embedding[key] for key in ("api_key", "base_url", "model")),
            "chat": all(chat.values()), "index": ready,
            "busy": not self.tasks.available,
        }

    def _guide_action(self, action: str, question: str) -> None:
        if QuickStartDialog.action_block_reason(action, self._guide_state()):
            self.open_guide()
            return
        handlers = {"directory": self.open_project, "zip": self.import_zip,
                    "settings": self.open_settings, "embedding": self.start_embedding,
                    "appearance": self.open_appearance}
        if action == "question":
            self.panel_buttons[2].setChecked(True)
            self.chat_panel.input.setPlainText(question)
            self.chat_panel.input.setFocus()
            self.statusBar().showMessage("示例问题已填入。可修改后点击回答并引用，或按 Enter 生成回答。")
        elif action in handlers:
            handlers[action]()

    def open_settings(self) -> None:
        if not self.tasks.available:
            return
        dialog = SettingsDialog(self.model_settings, self)
        dialog.settings_saved.connect(self._settings_saved)
        dialog.exec()

    def refresh_vector_status(self) -> None:
        """根据本地配置和当前版本索引刷新界面状态。"""
        if not self.current_version_id:
            self.vector_status_label.setText("向量：未打开项目")
            return
        cfg = self._embedding_config()
        if not all(cfg[key] for key in ("api_key", "base_url", "model")):
            self.vector_status_label.setText("向量：未配置")
            return
        index = self.repository.find_ready_vector_index(self.current_version_id, cfg["model"], int(cfg["dimensions"]))
        if not index and self.repository.find_outdated_vector_index(self.current_version_id, cfg["model"], int(cfg["dimensions"])):
            self.vector_status_label.setText("向量：旧索引需重新生成")
            return
        self.vector_status_label.setText("向量：已完成" if index and Path(index["index_path"]).is_file() else "向量：未生成")

    def _settings_saved(self, _values: dict) -> None:
        self.chat_panel.set_chat_model(self.model_settings.value("chat/model", "").strip())
        self.refresh_vector_status()
        self.statusBar().showMessage("模型与 API 配置已保存")

    def _has_embedding_config(self) -> bool:
        cfg = self._embedding_config()
        return all(cfg[key] for key in ("api_key", "base_url", "model"))

    def _chat_config(self) -> dict[str, str]:
        return {
            "api_key": self.model_settings.value("chat/key", "").strip(),
            "base_url": self.model_settings.value("chat/url", "").strip(),
            "model": self.model_settings.value("chat/model", "").strip(),
        }

    def _has_chat_config(self) -> bool:
        return all(self._chat_config().values())

    def start_embedding(self) -> None:
        if not self.tasks.available:
            return
        if not self.current_version_id:
            QMessageBox.information(self, "尚未打开项目", "请先导入项目并生成代码块。")
            return
        if not self._has_embedding_config():
            self.statusBar().showMessage("Embedding 配置不完整，请在设置中填写 API 地址和密钥")
            return
        chunk_count = self.repository.count_chunks(self.current_version_id)
        if not chunk_count:
            QMessageBox.information(self, "没有代码块", "当前版本没有可向量化的代码块。")
            return
        cfg = self._embedding_config()
        existing = self.repository.find_ready_vector_index(self.current_version_id, cfg["model"], int(cfg["dimensions"]))
        if existing and Path(existing["index_path"]).is_file():
            self.refresh_vector_status()
            self.statusBar().showMessage("当前版本已有可用向量索引")
            return
        if not self.tasks.available:
            return
        version_id = self.current_version_id
        self.vector_status_label.setText("向量：生成中")
        self.progress_panel.start("正在生成当前版本向量")
        self.tasks.start("embedding", lambda token, emit: workflows.embed(
            self.embedding_service, self.vector_service, version_id, None, cfg, token, emit))

    def _embedding_progress(self, payload) -> None:
        if isinstance(payload, dict):
            state = {key: int(payload.get(key, 0)) for key in ("total", "reused", "generated", "remaining")}
            self._embedding_progress_state = state
            done = state["reused"] + state["generated"]
            total = state["total"]
            self.progress_panel.update_progress("向量化代码块", done, total)
            self._update_progress_peek(
                f"向量化 {done}/{total} · 已复用 {state['reused']} · 本次 {state['generated']} · 剩余 {state['remaining']}"
            )
            self.statusBar().showMessage(
                f"向量化中：{done}/{total}（已复用 {state['reused']}，本次生成 {state['generated']}，剩余 {state['remaining']}）"
            )
            return
        done, total = payload
        self._embedding_progress_state = {"total": total, "reused": 0, "generated": done, "remaining": max(0, total - done)}
        self.progress_panel.update_progress("向量化代码块", done, total)
        self._update_progress_peek(f"向量化 {done}/{total}")
        self.statusBar().showMessage(f"向量化中：{done}/{total}")

    def _embedding_finished(self, index) -> None:
        self.vector_status_label.setText(f"向量：已完成（{index.chunk_count} 个）")
        message = f"向量索引已生成：{index.chunk_count} 个代码块，维度 {index.dimensions}"
        self.statusBar().showMessage(message)
        self.progress_panel.finish(message)

    def _embedding_failed(self, message: str) -> None:
        self.vector_status_label.setText("向量：失败")
        self.progress_panel.fail(f"向量化失败：{message}")
        if not self._closing:
            QMessageBox.critical(self, "向量化失败", message)
        self.statusBar().showMessage("向量化失败")

    def _embedding_cancelled(self, message: str) -> None:
        self.refresh_vector_status()
        self.progress_panel.cancel_done(message)
        generated = self._embedding_progress_state.get("generated", 0)
        reused = self._embedding_progress_state.get("reused", 0)
        self.statusBar().showMessage(f"向量化已取消，已保存 {generated} 个新向量，已复用 {reused} 个")

    def run_semantic_search(self) -> None:
        """只检索、不生成回答的旧入口。

        问答区已移除“语义检索”按钮，用户统一使用“回答并引用”的完整检索与生成
        链路；该方法保留给自动化测试和内部调用，不再出现在界面中。
        """
        if not self.tasks.available:
            return
        question = self.chat_panel.question_text()
        if not question:
            return
        self.chat_panel.add_user(question)
        self.chat_panel.clear_question()
        self.chat_panel.scroll_to_bottom()
        if not self.current_project_id or not self.current_version_id:
            self.chat_panel.add_assistant_notice("请先导入项目文件，再开始语义检索。", "warning")
            return
        if not self._has_embedding_config():
            self.chat_panel.add_assistant_notice("当前还没有完成 Embedding 配置，请先在设置中填写模型信息。", "warning")
            return
        if not self.tasks.available:
            return
        cfg, version_id = self._embedding_config(), self.current_version_id
        self.statusBar().showMessage("正在检索代码…")
        chat_cfg = self._chat_config()
        self.tasks.start("search", lambda token, emit: workflows.search(
            self.embedding_service, self.vector_service, self.repository, version_id, question, cfg, token,
            self.chat_service, chat_cfg, self.chat_panel.analysis_mode()))

    def _search_finished(self, payload):
        rows, scores = payload["rows"], payload["scores"]
        confidence = payload.get("confidence_scores", scores)
        score_mode = payload.get("score_mode", "vector_fallback")
        self._show_search_results(rows, scores, confidence, score_mode)
        if rows:
            if score_mode == "full":
                note = "已应用与问答一致的多维证据支持度；评分缺失项留空，不以向量分代替。"
            else:
                note = "AI 证据评分不可用，结果只按向量相关性排序。"
            self.chat_panel.add_note(note)
            self.chat_panel.add_evidence(
                self._evidence_items(rows, scores, confidence, payload.get("analyses")),
                title="检索结果（点击定位源码）",
            )
        else:
            self.chat_panel.add_note("没有检索到相关代码块，可以换一种问法再试。")
        self.chat_panel.scroll_to_bottom()
        self.statusBar().showMessage(f"语义检索完成：返回 {len(rows)} 个结果")

    def _search_failed(self, message):
        self.chat_panel.add_note(f"检索失败：{message}", tone="error")
        self.chat_panel.scroll_to_bottom()
        self.statusBar().showMessage("语义检索失败")

    def _search_cancelled(self, message):
        self.chat_panel.add_note("检索已停止")
        self.chat_panel.scroll_to_bottom()
        self.statusBar().showMessage("检索已停止")

    def _evidence_items(self, rows, scores: dict[str, float], confidence: dict[str, float] | None = None,
                        analyses: dict[str, dict] | None = None, limit: int | None = None) -> list[dict]:
        """把代码块行和相似度整理成证据卡片需要的数据。"""
        selected = rows if limit is None else rows[:limit]
        confidence = confidence or scores
        analyses = analyses or {}
        items = []
        for number, row in enumerate(selected, 1):
            items.append({
                "number": number,
                "chunk_id": row["chunk_id"],
                "path": row["relative_path"],
                "symbol": row["symbol_name"] or "未命名",
                "start_line": row["start_line"],
                "end_line": row["end_line"],
                "score": float(confidence.get(row["chunk_id"], scores.get(row["chunk_id"], 0.0))),
                "final_score": float(confidence.get(row["chunk_id"], scores.get(row["chunk_id"], 0.0))),
                "vector_score": float(scores.get(row["chunk_id"], 0.0)),
                "ai_score": analyses.get(row["chunk_id"], {}).get("ai_score"),
                "evidence_role": analyses.get(row["chunk_id"], {}).get("evidence_role"),
                "evidence_points": analyses.get(row["chunk_id"], {}).get("evidence_points", []),
                "limitations": analyses.get(row["chunk_id"], {}).get("limitations", ""),
                "reason": analyses.get(row["chunk_id"], {}).get("reason", ""),
                "absolute_path": row["absolute_path"],
            })
        return items

    def _set_temporary_confidence(self, scores: dict[str, float], mode: str) -> None:
        self._temporary_confidence_scores = dict(scores)
        self._temporary_score_mode = mode
        has_support = mode in {"full", "unverified", "ai_weighted"}
        self.chunk_table.setColumnCount(9 if has_support else 8)
        labels = ["文件路径", "语言", "节点", "函数/类名", "起始行", "结束行", "分块方式", "向量相关性"]
        if has_support:
            labels.append("证据支持度" if mode in {"full", "unverified"} else "临时证据分")
        self.chunk_table.setHorizontalHeaderLabels(labels)

    def _clear_temporary_confidence(self) -> None:
        self._temporary_confidence_scores = {}
        self._temporary_score_mode = ""
        if hasattr(self, "chunk_table"):
            self.chunk_table.setColumnCount(8)
            self.chunk_table.setHorizontalHeaderLabels(
                ["文件路径", "语言", "节点", "函数/类名", "起始行", "结束行", "分块方式", "相似度"]
            )

    def _show_search_results(self, rows, scores: dict[str, float],
                             confidence: dict[str, float] | None = None,
                             score_mode: str = "vector_fallback") -> None:
        self._set_temporary_confidence(confidence or scores, score_mode)
        self._chunk_paged = False
        self.chunk_prev_button.setEnabled(False)
        self.chunk_next_button.setEnabled(False)
        self.chunk_page_label.setText("")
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
                "confidence": (confidence if confidence is not None else scores).get(row["chunk_id"]),
                "absolute_path": row["absolute_path"],
            }
            for row in rows
        ])
        # 有证据评估时按支持度排序，否则只按向量相关性排序。
        self.chunk_table.sortItems(8 if self.chunk_table.columnCount() > 8 else 7,
                                   Qt.SortOrder.DescendingOrder)

    def _fill_chunk_table(self, records: list[dict]) -> None:
        """统一填充代码块表格；填充期间关闭排序和信号，避免行序跳动和误触发定位。"""
        self.chunk_table.setSortingEnabled(False)
        self.chunk_table.blockSignals(True)
        self.chunk_table.setRowCount(0)
        for record in records:
            index = self.chunk_table.rowCount()
            self.chunk_table.insertRow(index)
            self._set_chunk_row(index, record)
        self.chunk_table.blockSignals(False)
        self.chunk_table.setSortingEnabled(not self._chunk_paged)
        if not self._chunk_paged:
            self._apply_chunk_filter()

    def _set_chunk_row(self, index: int, record: dict) -> None:
        for column, key in enumerate(("relative_path", "language", "node_type", "symbol_name")):
            item = QTableWidgetItem(str(record[key]))
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, record["absolute_path"])
            if column in (0, 3):
                # 窄面板会省略长路径和长符号名，悬停显示完整内容。
                item.setToolTip(str(record[key]))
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
        if self.chunk_table.columnCount() > 8:
            confidence_item = QTableWidgetItem()
            if record.get("confidence") is not None:
                confidence_item.setData(Qt.ItemDataRole.DisplayRole, float(record["confidence"]))
            self.chunk_table.setItem(index, 8, confidence_item)

    def _apply_chunk_filter(self) -> None:
        """按路径、语言、节点类型、符号名和解析方式过滤表格行。"""
        if self._chunk_paged:
            self._chunk_page = 0
            self._refresh_chunk_page()
            return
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
        unavailable = payload.get("unavailable_reason")
        if unavailable:
            QMessageBox.information(self, "无法定位源码", unavailable)
            return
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
        self.project_stack.setCurrentWidget(self.file_tree)
        self.code_stack.setCurrentWidget(self.code_splitter)
        for widget in (self.file_filter, self.tree_toggle_button,
                       self.vector_status_label, self.embed_button, self.location_label):
            widget.show()
        self.project_display_name = display_name or root.name or str(root)
        self.header.set_project(self.project_display_name)
        self.file_filter.clear()
        self.file_tree._expanded_before_filter = None
        self.file_tree.clear()
        root_item = QTreeWidgetItem([self.project_display_name])
        root_item.setIcon(0, icon("folder", "#64748B", 16))
        root_item.setData(0, Qt.ItemDataRole.UserRole, str(root))
        root_item.setToolTip(0, str(root.absolute()))
        self.file_tree.addTopLevelItem(root_item)
        self._add_children(root_item, root)
        root_item.setExpanded(True)
        self._sync_tree_toggle()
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
                child.setIcon(0, icon("folder", "#64748B", 16))
                child.setData(0, Qt.ItemDataRole.UserRole, str(entry))
                child.setToolTip(0, str(entry.absolute()))
                parent_item.addChild(child)
                self._add_children(child, entry)
            elif entry.suffix.lower() in SUPPORTED_SUFFIXES:
                child = QTreeWidgetItem([entry.name])
                child.setIcon(0, file_icon(entry.name, 16))
                child.setData(0, Qt.ItemDataRole.UserRole, str(entry))
                child.setToolTip(0, str(entry.absolute()))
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
        self.file_icon_label.setPixmap(file_icon(path.name, 17).pixmap(17, 17))
        self.file_icon_label.show()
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
        if not self.tasks.available:
            return
        question = self.chat_panel.question_text()
        if not question:
            return
        # 提问时间在发送时确定，气泡悬停显示与数据库保存使用同一个时间戳。
        created_at = datetime.now(timezone.utc).isoformat()
        self.chat_panel.add_user(question, created_at)
        self.chat_panel.clear_question()
        self.chat_panel.scroll_to_bottom()
        if not self.current_project_id or not self.current_version_id:
            self.chat_panel.add_assistant_notice("请先导入项目文件，再开始问答。", "warning")
            return
        if not self._has_embedding_config():
            self.chat_panel.add_assistant_notice("当前还没有完成 Embedding 配置，请先在设置中填写模型信息。", "warning")
            return
        if not self._has_chat_config():
            self.chat_panel.add_assistant_notice("当前还没有完成 Chat 模型配置，请先在设置中填写 API 信息。", "warning")
            return
        embedding_config, chat_config = self._embedding_config(), self._chat_config()
        version_id = self.current_version_id
        history_context = ""
        enabled = str(self.model_settings.value("chat/history_enabled", "false")).lower() in {"1", "true", "yes"}
        if enabled and self.current_conversation_id and self.current_project_id:
            # Only read a conversation explicitly listed under this project and version.
            allowed_ids = {str(item["conversation_id"]) for item in
                           self.repository.list_conversations(self.current_project_id, version_id)}
            if self.current_conversation_id in allowed_ids:
                transcript = self.repository.conversation_transcript(self.current_conversation_id)
                history_context = build_conversation_context(
                    transcript,
                    self.model_settings.value("chat/history_turns", "3"),
                    self.model_settings.value("chat/history_char_budget", "6000"),
                )
        self.statusBar().showMessage("正在检索代码并生成带引用的回答…")
        self._pending_question_created_at = created_at
        self.tasks.start("answer", lambda token, emit: workflows.answer(
            self.embedding_service, self.vector_service, self.repository, self.chat_service,
            version_id, question, embedding_config, chat_config, token, emit,
            self.chat_panel.analysis_mode(), history_context))

    def _answer_delta(self, text: str) -> None:
        self.chat_panel.append_stream(text)
        self.statusBar().showMessage("正在生成回答…")

    def _answer_cancelled(self, message):
        self._pending_question_created_at = None
        self.chat_panel.stop_stream()
        self.chat_panel.scroll_to_bottom()
        self.statusBar().showMessage("回答已停止，未保存")

    def _answer_finished(self, payload: dict) -> None:
        if not self.current_project_id:
            return
        if self.tasks.token is not None and self.tasks.token.cancelled:
            self._answer_cancelled("任务已停止")
            return
        conversation_id = self.current_conversation_id or str(uuid4())
        # 与提问气泡共用发送时间，历史回放显示的时间与数据库记录一致。
        now = self._pending_question_created_at or datetime.now(timezone.utc).isoformat()
        self._pending_question_created_at = None
        reliability = payload.get("reliability")
        no_code_evidence = payload.get("score_mode") == "no_code_evidence"
        level = "不适用" if no_code_evidence else reliability["level"] if reliability else "待核验"
        reason = ("未使用代码证据，回答不进行源码可靠度评分" if no_code_evidence else
                  "回答可靠度反映源码证据支持程度" if reliability else "核验未完成，不显示可靠度")
        question_message_id = str(uuid4())
        try:
            self.repository.save_completed_answer(
                conversation_id, self.current_project_id, payload["question"], payload["answer"],
                payload["evidence"], reliability["score"] if reliability else None,
                level, reason, now, payload, version_id=self.current_version_id,
                question_message_id=question_message_id,
            )
        except Exception as exc:
            self.chat_panel.fail_stream(f"回答已生成，但保存失败（{type(exc).__name__}），请重新提问")
            self.statusBar().showMessage("回答保存失败，未写入问答记录")
            return
        self.current_conversation_id = conversation_id
        self.chat_panel.mark_question_saved(now, question_message_id)
        # 新会话或追加问答都会改变会话列表的活跃时间与摘要。
        self._refresh_conversation_menu()
        self._show_search_results(
            payload["rows"], payload["scores"], payload.get("confidence_scores", payload["scores"]),
            payload.get("score_mode", "vector_fallback"),
        )
        evidence_mode = payload.get("evidence_mode", "normal")
        candidate_count = len(payload.get("rows", []))
        note = ("候选代码与当前问题关联度较低，本次未显示代码引用。"
                if evidence_mode == "low_confidence" else "")
        self.chat_panel.finish_stream(
            payload["answer"], None, "", None, note,
            reliability={"level": level, "reason": reason,
                         "score": reliability["score"] if reliability else None},
        )
        rows_by_chunk = {row["chunk_id"]: dict(row) for row in payload["rows"]}
        items = []
        for item in payload["evidence"]:
            entry = dict(item)
            entry["absolute_path"] = rows_by_chunk.get(item["chunk_id"], {}).get("absolute_path", "")
            items.append(entry)
        self.chat_panel.add_reliability(reliability, payload.get("retrieval_stats", {}),
                                        payload.get("score_mode", "unverified"), items)
        self.chat_panel.add_evidence(items)
        self.chat_panel.add_answer_statistics(payload)
        self.chat_panel.scroll_to_bottom()
        if no_code_evidence:
            self.statusBar().showMessage("对话已完成并保存 · 代码证据相关性低，未附加代码引用")
        elif payload.get("ai_available"):
            self.statusBar().showMessage(
                f"问答完成：AST 候选 {candidate_count}，AI 筛选 {payload.get('ai_selected_count', 0)}，"
                f"展示 {payload.get('displayed_count', 0)} 个代码块"
            )
        else:
            reason = payload.get("ai_fallback_reason") or "AI 证据评分不可用"
            self.statusBar().showMessage(
                f"问答完成：引用 {len(payload['evidence'])} 个代码块（使用向量相关度）"
            )

    def _answer_failed(self, message: str) -> None:
        self._pending_question_created_at = None
        self.chat_panel.fail_stream(message)
        self.chat_panel.scroll_to_bottom()
        self.statusBar().showMessage("回答未完成，未保存；可重新提问")

    def _conversation_entries(self) -> tuple[list[dict], list[dict]]:
        """返回当前项目当前版本的会话，以及没有版本归属的旧会话。"""
        if not self.current_version_id:
            return [], []
        return (self.repository.list_conversations(self.current_project_id, self.current_version_id),
                self.repository.list_unlinked_conversations(self.current_project_id))

    def _refresh_conversation_menu(self) -> None:
        conversations, unlinked = self._conversation_entries()
        self.chat_panel.set_conversations(conversations, self.current_conversation_id, unlinked)

    def _restore_conversation(self) -> None:
        """打开项目或切换版本后，恢复该版本最近使用的一次会话。"""
        self.current_conversation_id = None
        if not self.current_version_id:
            self.chat_panel.set_conversations([], None, [])
            self.chat_panel.reset_hint("", project_ready=False)
            return
        conversations, unlinked = self._conversation_entries()
        self.chat_panel.set_conversations(conversations, None, unlinked)
        if not conversations:
            self.chat_panel.reset_hint(
                "这个版本还没有历史问答。提问后会保存到当前项目当前版本，下次打开自动恢复。",
                project_ready=True)
            return
        self._load_conversation(str(conversations[0]["conversation_id"]))

    def _load_conversation(self, conversation_id: str, *, unlinked: bool = False) -> bool:
        """把一段历史会话回放到问答区，并决定后续提问写入哪段会话。"""
        transcript = self.repository.conversation_transcript(conversation_id)
        if not transcript:
            return False
        self.chat_panel.replay(transcript, unlinked=unlinked)
        # 未关联版本的旧会话只能查看：继续提问写入当前版本的新会话，避免跨版本串写。
        self.current_conversation_id = None if unlinked else conversation_id
        self._refresh_conversation_menu()
        started = str(transcript[0].get("created_at") or "")[:16].replace("T", " ")
        self.statusBar().showMessage(f"已恢复历史问答：{started} · 共 {len(transcript)} 条消息")
        return True

    def _on_conversation_activated(self, conversation_id: str, unlinked: bool) -> None:
        if not self.tasks.available:
            return
        if not self._load_conversation(str(conversation_id), unlinked=bool(unlinked)):
            QMessageBox.information(self, "历史问答为空", "这条会话没有可显示的消息，可能已被清理。")
            self._refresh_conversation_menu()

    def _start_new_conversation(self) -> None:
        """开始一段新会话；已经保存的会话保留在历史入口里。"""
        self.current_conversation_id = None
        self.chat_panel.reset_hint("", project_ready=bool(self.current_version_id))
        self._refresh_conversation_menu()

    def _on_new_conversation(self) -> None:
        if not self.tasks.available:
            return
        self.chat_panel.clear_question()
        self._start_new_conversation()
        self.chat_panel.input.setFocus()

    def _delete_chat_question(self, bubble) -> None:
        if not self.tasks.available or bubble.readonly or not self.chat_panel.contains_question(bubble):
            return
        conversation_id = self.current_conversation_id
        project_id, version_id = self.current_project_id, self.current_version_id
        saved = bool(bubble.message_id)
        if saved and not (conversation_id and project_id and version_id):
            return
        description = ("删除这条提问、对应回答及其引用和评估记录？此操作无法恢复。"
                       if saved else "从当前界面删除这条未保存的提问及其回复？")
        reply = QMessageBox.question(self, "删除提问", description,
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                     QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        if (not self.tasks.available or not self.chat_panel.contains_question(bubble)
                or (conversation_id, project_id, version_id) !=
                (self.current_conversation_id, self.current_project_id, self.current_version_id)):
            return
        if saved:
            try:
                empty = self.repository.delete_question_turn(
                    conversation_id, project_id, version_id, bubble.message_id)
            except Exception as exc:
                QMessageBox.warning(self, "删除提问失败", f"未删除任何消息。\n{exc}")
                return
            if empty:
                self.current_conversation_id = None
        self.chat_panel.remove_question(bubble)
        self._refresh_conversation_menu()
        self.statusBar().showMessage("已删除提问")

    def _ensure_conversation(self) -> None:
        if self.current_conversation_id or not self.current_project_id:
            return
        self.current_conversation_id = str(uuid4())
        self.repository.create_conversation(self.current_conversation_id, self.current_project_id,
                                            datetime.now(timezone.utc).isoformat(), self.current_version_id)

    def clear_chat(self) -> None:
        """删除当前会话在数据库中的消息、引用与评估记录，再清空界面。

        删除范围只限当前会话；提示中说明影响范围，失败时回滚并保留原数据，
        不会出现“界面已清空、重启后又回来”的假清空。
        """
        if self.tasks.busy:
            # 生成中的迟到结果可能重新写入数据：先停止，等线程退出后再清空。
            if self.tasks.kind == "answer":
                self.cancel_current_task()
                self.statusBar().showMessage("正在停止回答，停止完成后再清空对话")
            else:
                self.statusBar().showMessage("请等待当前任务结束后再清空对话")
            return
        if not self.tasks.available:
            return
        conversation_id = self.current_conversation_id
        if not conversation_id:
            self._start_new_conversation()
            self.statusBar().showMessage("对话已清空")
            return
        owner = self.repository.conversation_owner(conversation_id)
        if owner is None:
            # 会话已不存在（例如被其他方式清理）：只刷新界面，不触碰其他历史。
            self._start_new_conversation()
            self.statusBar().showMessage("原会话已不存在，已刷新对话区")
            return
        if (owner.get("project_id") != self.current_project_id
                or owner.get("version_id") != self.current_version_id):
            QMessageBox.warning(
                self, "无法清空对话",
                "当前会话不属于正在打开的项目版本。为避免误删其他项目或版本的历史，"
                "本次没有删除任何数据。")
            return
        conversations, _unlinked = self._conversation_entries()
        message_count = next(
            (int(entry.get("message_count") or 0) for entry in conversations
             if str(entry.get("conversation_id")) == conversation_id), 0)
        reply = QMessageBox.question(
            self, "清空对话",
            f"将删除当前会话的 {message_count} 条消息，以及这些消息的引用、证据评分和"
            "评估记录。\n当前项目版本的其他会话，以及其他项目或版本的历史都不会受影响；"
            "删除后无法恢复。\n\n是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            self.statusBar().showMessage("已取消清空对话，数据保持不变")
            return
        try:
            counts = self.repository.delete_conversation(
                conversation_id, self.current_project_id, self.current_version_id)
        except Exception as exc:
            # 数据库事务已回滚，界面保持原样，不能假装已经清空。
            QMessageBox.critical(
                self, "清空对话失败",
                f"删除未完成，数据库已回滚，原会话保持不变。\n{type(exc).__name__}: {exc}")
            self.statusBar().showMessage("清空对话失败，数据保持不变")
            return
        self._start_new_conversation()
        self.statusBar().showMessage(
            f"已清空当前会话：删除 {counts.get('messages', 0)} 条消息、"
            f"{counts.get('evidences', 0)} 条引用；其他会话未受影响")



def main() -> int:
    from app.runtime.windows_support import set_taskbar_identity
    set_taskbar_identity()
    app = QApplication(sys.argv)
    from ui.application_icon import apply_application_icon
    apply_application_icon(app)
    app.setApplicationName("CodeTrace")
    app.setOrganizationName("ASTSystem")
    data = application_data_dir()
    data.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(data / "instance.lock"))
    if not lock.tryLock(0):
        QMessageBox.information(None, "CodeTrace", "程序已经运行，请切换到已打开的窗口。")
        return 0
    import ctypes
    # Installer/uninstaller use this mutex to ask for normal exit, never forced closure.
    ctypes.windll.kernel32.CreateMutexW.restype = ctypes.c_void_p
    install_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "CodeTraceSystem.Running")
    from app.storage.database_upgrade import database_version, rebuild_database, clear_invalid_indexes, recover_interrupted_rebuild
    from app.updates.release import SCHEMA_VERSION, COMPATIBLE_SCHEMA_VERSIONS
    database = data / "data" / DATABASE_FILENAME
    recover_interrupted_rebuild(database)
    version = database_version(database)
    if version > SCHEMA_VERSION:
        QMessageBox.critical(None, "数据库版本不兼容", "本机数据库由更新版本创建，请安装兼容的新版本。未修改任何数据。")
        return 1
    # Baseline 0/1 is compatible. Future releases must explicitly add local upgrade rules.
    if database.exists() and version not in COMPATIBLE_SCHEMA_VERSIONS:
        reply = QMessageBox.warning(None, "数据库升级确认", "此版本需要重建本机数据库，将删除项目、版本、聊天及向量数据，仅保留模型配置。原始项目和 ZIP 源码副本保留。是否继续？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return 1
        rebuild_database(database, confirmed=True)
        clear_invalid_indexes(data)
    window = CodeLensWindow()
    window.show()
    from app.updates.installation import report_startup_success
    QTimer.singleShot(0, report_startup_success)
    return app.exec()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--runtime-smoke":
        from app.runtime.runtime_smoke import run
        raise SystemExit(run(sys.argv[2]))
    raise SystemExit(main())
