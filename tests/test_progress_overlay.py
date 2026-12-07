from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from ui.task_progress import ProgressPanel, ProgressPeek


class ProgressOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = QWidget()
        self.host.resize(1000, 600)
        self.host.show()
        self.app.processEvents()
        self.panel = ProgressPanel(self.host)
        self.peek = ProgressPeek(self.host)

    def tearDown(self):
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()

    def test_collapse_hides_panel_without_emitting_cancel(self):
        cancelled = []
        collapsed = []
        self.panel.cancel_requested.connect(lambda: cancelled.append(True))
        self.panel.collapse_requested.connect(lambda: collapsed.append(True))
        self.panel.start("正在测试")
        self.assertTrue(self.panel.isVisible())
        self.panel.collapse()
        self.assertFalse(self.panel.isVisible())
        self.assertEqual(cancelled, [])
        self.assertEqual(len(collapsed), 1)

    def test_expand_and_peek_restore_panel(self):
        self.panel.start("正在测试")
        self.panel.collapse()
        self.peek.update_progress("测试 1/2")
        self.assertTrue(self.peek.isVisible())
        self.panel.expand()
        self.assertTrue(self.panel.isVisible())

    def test_cancel_button_remains_separate_from_collapse(self):
        cancelled = []
        self.panel.cancel_requested.connect(lambda: cancelled.append(True))
        self.panel.start("正在测试")
        self.panel.cancel_button.click()
        self.assertEqual(len(cancelled), 1)
        self.assertTrue(self.panel.isVisible())

    def test_collapse_button_is_in_top_right_corner(self):
        self.panel.resize(800, 180)
        self.panel.start("正在测试")
        self.app.processEvents()
        self.assertIs(self.panel.close_button.parentWidget(), self.panel.progress_header)
        self.assertEqual(self.panel.progress_header.width(), self.panel.width())
        self.assertEqual(self.panel.progress_header.height(), 28)
        self.assertGreaterEqual(self.panel.close_button.x(), self.panel.width() - 50)
        self.assertEqual(self.panel.close_button.width(), 38)
        self.assertEqual(self.panel.close_button.height(), 22)
        self.assertLessEqual(self.panel.close_button.y(), 8)

    def test_collapse_button_uses_arrow_cursor_but_header_remains_resizable(self):
        self.assertEqual(self.panel.close_button.cursor().shape(), Qt.CursorShape.ArrowCursor)
        self.assertEqual(self.panel.progress_header.cursor().shape(), Qt.CursorShape.SizeVerCursor)

    def test_header_to_body_gap_is_ten_pixels(self):
        self.panel.resize(800, 300)
        self.panel.start("正在测试")
        self.panel.update_progress("处理", 2, 10)
        self.app.processEvents()
        body = self.panel.findChild(QWidget, "progressBody")
        self.assertIsNotNone(body)
        self.assertEqual(body.geometry().top(), self.panel.progress_header.height())
        self.assertEqual(self.panel.title_label.geometry().top(), 10)

    def test_status_and_bar_remain_a_compact_top_group(self):
        self.panel.resize(800, 500)
        self.panel.start("正在测试")
        self.panel.update_progress("处理", 2, 10)
        self.app.processEvents()
        self.assertLess(self.panel.bar.y() - self.panel.title_label.y(), 42)

    def test_drag_height_can_reach_full_panel_range(self):
        self.panel.resize(800, 600)
        self.panel.start("正在测试")
        self.panel._drag_height(10000)
        self.assertEqual(self.panel._height, 64)


if __name__ == "__main__":
    unittest.main()
