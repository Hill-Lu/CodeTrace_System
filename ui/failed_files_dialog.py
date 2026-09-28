"""解析失败文件详情对话框：列出失败路径与原因，并支持复制。"""

from __future__ import annotations

from typing import Any, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


class FailedFilesDialog(QDialog):
    """展示某个版本里解析失败的文件；行可选中后复制路径。"""

    def __init__(self, rows: Sequence[Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("解析失败的文件")
        self.resize(760, 460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        intro = QLabel(
            f"共 {len(rows)} 个文件未能完成 AST 解析。这些文件已跳过，不影响其它文件的检索。"
        )
        intro.setObjectName("mutedLabel")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.table = QTableWidget(len(rows), 2)
        self.table.setHorizontalHeaderLabels(["文件路径", "失败原因"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for index, row in enumerate(rows):
            path = _field(row, "relative_path", "（未知路径）")
            reason = _field(row, "error_message", "解析失败")
            path_item = QTableWidgetItem(path)
            path_item.setToolTip(path)
            self.table.setItem(index, 0, path_item)
            reason_item = QTableWidgetItem(reason)
            reason_item.setToolTip(reason)
            self.table.setItem(index, 1, reason_item)
        layout.addWidget(self.table, 1)

        footer = QHBoxLayout()
        copy_selected = QPushButton("复制所选路径")
        copy_selected.setObjectName("ghostButton")
        copy_selected.clicked.connect(self._copy_selected)
        footer.addWidget(copy_selected)
        copy_all = QPushButton("复制全部")
        copy_all.setObjectName("ghostButton")
        copy_all.clicked.connect(lambda: self._copy("\n".join(f"{row[0]}\t{row[1]}" for row in self._rows())))
        footer.addWidget(copy_all)
        footer.addStretch()
        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.accept)
        footer.addWidget(close_button)
        layout.addLayout(footer)

        self.status_label = QLabel("")
        self.status_label.setObjectName("mutedLabel")
        layout.addWidget(self.status_label)

    def _rows(self) -> list[tuple[str, str]]:
        return [
            (
                self.table.item(index, 0).text() if self.table.item(index, 0) else "",
                self.table.item(index, 1).text() if self.table.item(index, 1) else "",
            )
            for index in range(self.table.rowCount())
        ]

    def _copy_selected(self) -> None:
        selection = sorted({item.row() for item in self.table.selectedItems()})
        if not selection:
            self.status_label.setText("请先选择要复制的行。")
            return
        rows = self._rows()
        self._copy("\n".join(f"{rows[row][0]}\t{rows[row][1]}" for row in selection))

    def _copy(self, text: str) -> None:
        if not text.strip():
            self.status_label.setText("没有可复制的内容。")
            return
        QApplication.clipboard().setText(text)
        lines = len([line for line in text.splitlines() if line.strip()])
        self.status_label.setText(f"已复制 {lines} 行到剪贴板。")


def _field(row: Any, key: str, default: str) -> str:
    """兼容 sqlite3.Row 和普通字典两种取值方式。"""
    try:
        value = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return str(value) if value else default
