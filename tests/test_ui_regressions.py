from __future__ import annotations

import sqlite3
import unittest
from unittest.mock import Mock

from main import CodeLensWindow
from ui.code_highlighter import CodeHighlighter, IDENTIFIER, LANGUAGES


class UIRegressionTests(unittest.TestCase):
    def test_answer_evidence_accepts_sqlite_rows(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        try:
            row = connection.execute(
                "SELECT 'chunk-1' AS chunk_id, 'C:/demo/main.py' AS absolute_path"
            ).fetchone()
        finally:
            connection.close()
        window = Mock()
        window.tasks.token = None
        payload = {
            "question": "函数在哪里？", "answer": "见 [1]。",
            "rows": [row], "scores": {"chunk-1": 0.8}, "average_score": 0.8,
            "evidence": [{"chunk_id": "chunk-1", "number": 1,
                          "path": "main.py", "start_line": 1, "end_line": 2}],
        }
        CodeLensWindow._answer_finished(window, payload)
        items = window.chat_panel.add_evidence.call_args.args[0]
        self.assertEqual(items[0]["absolute_path"], "C:/demo/main.py")
        window.statusBar().showMessage.assert_called_once()

    def test_unicode_highlighting_does_not_dereference_empty_matches(self):
        highlighter = Mock()
        highlighter.rules = LANGUAGES["python"]
        highlighter.previousBlockState.return_value = -1
        for source in ("def 计算总和(数量):", "结果 = 123", "面积 = ²", "class 示例:"):
            with self.subTest(source=source):
                CodeHighlighter.highlightBlock(highlighter, source)
        self.assertEqual(IDENTIFIER.match("计算总和").group(), "计算总和")
        self.assertEqual(IDENTIFIER.match("_value2").group(), "_value2")


if __name__ == "__main__":
    unittest.main()
