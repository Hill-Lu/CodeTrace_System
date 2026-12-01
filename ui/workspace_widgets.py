"""工作区通用桌面组件：紧凑文件树、带行号只读代码编辑器与三栏级联分隔器。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QSplitter,
    QSplitterHandle,
    QTreeWidget,
    QWidget,
)

from ui.icons import icon
from ui.theme import ACCENT, current_colors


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


class LineNumberArea(QWidget):
    """The narrow gutter that paints source line numbers."""

    def __init__(self, editor: "CodeEditor") -> None:
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API name
        return QSize(self.editor.line_number_area_width(), 0)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self.editor.paint_line_number_area(event)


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
