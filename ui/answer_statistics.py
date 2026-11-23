"""Compact, responsive statistics shared by live answers and history."""
from math import isfinite

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QBoxLayout, QFrame, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _number(value, *, decimals=0, suffix="", scale=1):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
        return "未记录"
    return f"{value / scale:,.{decimals}f}{suffix}"


class AnswerStatisticsCard(QFrame):
    def __init__(self, details: dict, *, historical: bool = False) -> None:
        super().__init__()
        self.setObjectName("answerStatisticsCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)
        self._groups = []
        self._columns = 0
        self._label(layout, "回答统计", "sectionTitle")
        retrieval = _mapping(details.get("retrieval_stats"))
        assessment = _mapping(details.get("assessment_stats"))
        usage = _mapping(details.get("chat_metrics"))
        self._label(layout, "检索与评估", "answerStatsHeading")
        if retrieval or assessment:
            self._group(layout, (
                ("项目代码块", _number(retrieval.get("total_chunks"))),
                ("向量初选", _number(retrieval.get("vector_initial"))),
                ("精确匹配", _number(retrieval.get("exact_matches"))),
                ("关系补充", _number(retrieval.get("relation_added"))),
                ("去重后", _number(retrieval.get("after_dedup"))),
                ("详细评估", _number(assessment.get("evaluated"))),
                ("评估失败", _number(assessment.get("failed"))),
                ("最终引用", _number(retrieval.get("final_evidence"))),
            ))
        else:
            self._label(layout, "该记录未保存检索与评估统计。", "mutedLabel")
        if assessment.get("calibration_fallback"):
            self._label(layout, "校准未完成，沿用多维评分排序。", "mutedLabel")

        divider = QFrame()
        divider.setObjectName("answerStatsDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        self._label(layout, "模型用量", "answerStatsHeading")
        if usage:
            self._group(layout, (
                ("请求次数", _number(usage.get("requests"), suffix=" 次")),
                ("总耗时", _number(usage.get("elapsed_ms"), decimals=1, suffix=" 秒", scale=1000)),
                ("输入字符", _number(usage.get("input_chars"))),
                ("输出字符", _number(usage.get("output_chars"))),
                ("输入 token", _number(usage.get("prompt_tokens"))),
                ("输出 token", _number(usage.get("completion_tokens"))),
            ))
        else:
            self._label(layout, "这条旧记录未保存模型用量和耗时。" if historical
                        else "本次未返回模型用量和耗时。", "mutedLabel")
        self._reflow()

    @staticmethod
    def _label(layout, text: str, name: str) -> None:
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setObjectName(name)
        layout.addWidget(label)

    def _group(self, layout, entries) -> None:
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        cells = []
        for name, value in entries:
            cell = QWidget()
            cell.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            inner = QVBoxLayout(cell)
            inner.setContentsMargins(0, 1, 0, 1)
            inner.setSpacing(1)
            self._label(inner, name, "mutedLabel")
            self._label(inner, value, "answerStatsValue")
            cells.append(cell)
        layout.addLayout(grid)
        self._groups.append((grid, cells))

    def _reflow(self) -> None:
        width = self.contentsRect().width()
        columns = 4 if width >= 430 else 2 if width >= 300 else 1
        if columns == self._columns:
            return
        self._columns = columns
        for grid, cells in self._groups:
            for cell in cells:
                grid.removeWidget(cell)
            for column in range(4):
                grid.setColumnStretch(column, int(column < columns))
            for index, cell in enumerate(cells):
                inner = cell.layout()
                inner.setDirection(QBoxLayout.Direction.LeftToRight if columns == 1
                                   else QBoxLayout.Direction.TopToBottom)
                inner.setSpacing(8 if columns == 1 else 1)
                grid.addWidget(cell, index // columns, index % columns)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._reflow()
