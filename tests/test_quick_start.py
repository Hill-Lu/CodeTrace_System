from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from app.storage.database import Repository
from main import CodeLensWindow
from ui.quick_start import EXAMPLE_QUESTIONS, PAGES, QuickStartDialog, should_show_guide


class QuickStartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        self.settings.setValue("guide/seen", True)
        repository = Repository(root / "test.sqlite3")
        with patch("main.QSettings", return_value=self.settings), patch("main.Repository", return_value=repository):
            self.window = CodeLensWindow()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.settings.sync()
        self.temp.cleanup()

    def test_first_launch_guide_replaces_api_wizard_and_can_reopen(self):
        self.settings.remove("guide/seen")
        self.assertTrue(should_show_guide(self.settings))
        with patch("main.SettingsDialog") as api_dialog:
            self.app.processEvents()
            guide = self.window._guide_dialog
            self.assertIsNotNone(guide)
            self.assertTrue(guide.isVisible())
            api_dialog.assert_not_called()
        guide.reject()
        self.assertFalse(guide.isVisible())
        self.assertFalse(should_show_guide(self.settings))
        self.window.open_guide()
        guide.navigation.setCurrentRow(len(PAGES) - 1)
        guide.next.click()
        self.assertFalse(guide.isVisible())
        self.assertFalse(should_show_guide(self.settings))
        self.window.maybe_show_guide()
        self.assertFalse(guide.isVisible())
        action = next(action for action in self.window.menuBar().actions() if action.text() == "新手指南")
        self.assertEqual(action.shortcut().toString(), "F1")
        action.trigger()
        self.assertIs(self.window._guide_dialog, guide)
        self.assertTrue(guide.isVisible())

    def test_reading_position_and_startup_preference_are_persisted(self):
        self.window.open_guide()
        guide = self.window._guide_dialog
        guide.navigation.setCurrentRow(3)
        guide.show_on_start.setChecked(True)
        guide.close()
        self.assertFalse(guide.isVisible())
        self.assertTrue(guide.windowFlags() & Qt.WindowType.WindowCloseButtonHint)
        reloaded = QSettings(self.settings.fileName(), QSettings.Format.IniFormat)
        self.assertTrue(should_show_guide(reloaded))
        reopened = QuickStartDialog(reloaded, lambda: {}, self.window)
        self.assertEqual(reopened.navigation.currentRow(), 3)
        reopened.navigation.setCurrentRow(len(PAGES) - 1)
        reopened.show_on_start.setChecked(False)
        reopened.show()
        reopened.next.click()
        self.assertFalse(reopened.isVisible())
        self.assertFalse(should_show_guide(reloaded))

    def test_prerequisites_and_live_busy_state(self):
        state = {}
        guide = QuickStartDialog(self.settings, lambda: state, self.window)
        guide.navigation.setCurrentRow(3)
        self.assertFalse(guide.action_buttons["embedding"].isEnabled())
        self.assertIn("导入", guide.action_hint.text())
        state.update(project=True, embedding=True)
        guide.refresh_state()
        self.assertTrue(guide.action_buttons["embedding"].isEnabled())
        guide.navigation.setCurrentRow(4)
        self.assertFalse(guide.action_buttons["question"].isEnabled())
        state["index"] = True
        guide.refresh_state()
        self.assertTrue(guide.action_buttons["question"].isEnabled())
        state["busy"] = True
        guide.refresh_state()
        self.assertFalse(guide.action_buttons["question"].isEnabled())
        self.assertIn("任务", guide.action_hint.text())
        guide.close()

    def test_actions_use_existing_workflows_and_example_does_not_submit(self):
        self.window._guide_state = lambda: dict(project=True, embedding=True, index=True, chat=True)
        self.window.open_guide()
        guide = self.window._guide_dialog
        for page, action, method in ((1, "directory", "open_project"), (1, "zip", "import_zip"),
                                     (2, "settings", "open_settings"), (3, "embedding", "start_embedding"),
                                     (5, "appearance", "open_appearance")):
            with self.subTest(action=action), patch.object(self.window, method) as handler:
                guide.show()
                guide.navigation.setCurrentRow(page)
                guide.action_buttons[action].click()
                handler.assert_called_once_with()
                self.assertTrue(guide.isVisible())
        guide.show()
        guide.navigation.setCurrentRow(4)
        self.window.panel_buttons[2].setChecked(False)
        submitted = Mock()
        self.window.chat_panel.ask_requested.connect(submitted)
        guide.action_buttons["question"].click()
        self.assertEqual(self.window.chat_panel.question_text(), EXAMPLE_QUESTIONS[0])
        self.assertTrue(self.window.panel_buttons[2].isChecked())
        submitted.assert_not_called()
        self.assertFalse(self.window._answer_busy)


if __name__ == "__main__":
    unittest.main()
