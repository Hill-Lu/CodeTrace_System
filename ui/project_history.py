"""项目历史：重新打开已保存的项目，或仅隐藏历史入口。"""
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QMessageBox, QSizePolicy,
)


class ElidedPathLabel(QLabel):
    """路径随可用宽度缩略，完整内容保留在悬停提示中。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full_text = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)

    def set_path(self, text):
        self._full_text = text
        self.setToolTip(text)
        self._update_text()

    def _update_text(self):
        self.setText(self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideMiddle, max(0, self.contentsRect().width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_text()


class ProjectHistoryDialog(QDialog):
    def __init__(self, repository, open_project, parent=None, *, relocate_project=None,
                 notice="", selected_project_id=None):
        super().__init__(parent)
        self.repository = repository
        self.open_project = open_project
        self.relocate_project = relocate_project
        self.setWindowTitle("项目历史")
        self.resize(860, 480)
        layout = QVBoxLayout(self)
        self.notice = QLabel(notice)
        self.notice.setWordWrap(True)
        self.notice.setVisible(bool(notice))
        layout.addWidget(self.notice)
        self.summary = QLabel()
        self.summary.setObjectName("mutedLabel")
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["项目名称", "路径", "最近打开时间", "可用状态"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.itemDoubleClicked.connect(lambda *_: self._open_selected())
        layout.addWidget(self.table, 1)
        self.work_directory = ElidedPathLabel()
        self.work_directory.setObjectName("mutedLabel")
        layout.addWidget(self.work_directory)
        self.selection_detail = QLabel()
        self.selection_detail.setWordWrap(True)
        self.selection_detail.setObjectName("mutedLabel")
        layout.addWidget(self.selection_detail)
        note = QLabel("移除仅隐藏历史记录，不删除原始文件、已保存版本或向量索引。重新导入后会再次显示。")
        note.setWordWrap(True)
        note.setObjectName("mutedLabel")
        layout.addWidget(note)
        actions = QHBoxLayout()
        self.open_button = QPushButton("重新打开")
        self.open_button.clicked.connect(self._open_selected)
        actions.addWidget(self.open_button)
        self.relocate_button = QPushButton("重新定位")
        self.relocate_button.setObjectName("ghostButton")
        self.relocate_button.setToolTip("选择项目的新目录并重新扫描，旧版本和文件保留")
        self.relocate_button.clicked.connect(self._relocate_selected)
        actions.addWidget(self.relocate_button)
        self.remove_button = QPushButton("从历史中移除")
        self.remove_button.setObjectName("ghostButton")
        self.remove_button.clicked.connect(self._remove_selected)
        actions.addWidget(self.remove_button)
        refresh = QPushButton("刷新")
        refresh.setObjectName("ghostButton")
        refresh.clicked.connect(self.refresh)
        actions.addWidget(refresh)
        actions.addStretch()
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.refresh()
        if selected_project_id:
            for index, row in enumerate(self.rows):
                if row["project_id"] == selected_project_id:
                    self.table.selectRow(index)
                    break

    def refresh(self):
        self.rows = self.repository.list_project_history()
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            opened = row["last_opened_at"]
            try:
                opened = datetime.fromisoformat(opened).astimezone().strftime("%Y-%m-%d %H:%M:%S") if opened else "尚无打开记录"
            except ValueError:
                pass
            for column, value in enumerate((row["name"], row["source_path"], opened, row["availability"])):
                item = QTableWidgetItem(str(value))
                item.setToolTip(row["availability_detail"] if column == 3 else str(value))
                self.table.setItem(index, column, item)
        self.summary.setText(f"共 {len(self.rows)} 个项目" if self.rows else self.repository.project_history_empty_message())
        self.summary.setWordWrap(True)
        if self.rows:
            self.table.selectRow(0)
        self._selection_changed()

    def _selected(self):
        index = self.table.currentRow()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def _selection_changed(self):
        row = self._selected()
        self.open_button.setEnabled(bool(row and row["available"]))
        self.remove_button.setEnabled(row is not None)
        self.relocate_button.setEnabled(row is not None and self.relocate_project is not None)
        is_zip = row is not None and row["source_type"] == "zip"
        self.relocate_button.setText("重新导入 ZIP" if is_zip else "重新定位")
        self.relocate_button.setToolTip("选择 ZIP 并重新解压扫描，旧版本保留" if is_zip
                                       else "选择移动或重命名后的目录并重新扫描，旧版本保留")
        detail = row["availability_detail"] if row else ""
        compact_path = bool(row and row["available"])
        self.work_directory.setVisible(compact_path)
        if compact_path:
            path_line, _, detail = detail.partition("\n")
            self.work_directory.set_path(path_line)
        self.selection_detail.setText(detail)
        self.selection_detail.setVisible(bool(detail))

    def _relocate_selected(self):
        row = self._selected()
        if row and self.relocate_project and self.relocate_project(row):
            self.accept()

    def _open_selected(self):
        row = self._selected()
        if row and row["available"] and self.open_project(row["version_id"]):
            self.accept()
        else:
            self.refresh()

    def _remove_selected(self):
        row = self._selected()
        if row:
            try:
                self.repository.remove_project_history(row["project_id"])
            except Exception as exc:
                QMessageBox.warning(self, "移除失败", str(exc))
                return
            self.refresh()
