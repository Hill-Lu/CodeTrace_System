from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ui.settings_dialog import SettingsDialog


class SettingsFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = QSettings(self.temp.name + "/settings.ini", QSettings.Format.IniFormat)
        for key, value in {"chat/url": "https://example.invalid/v1", "chat/model": "test-model",
                           "chat/key": "test-key", "embedding/key": "test-key",
                           "embedding/url": "https://example.invalid/v1"}.items():
            self.settings.setValue(key, value)
        self.dialog = SettingsDialog(self.settings)
        self.dialog.show()
        self.dialog.activateWindow()
        self.app.processEvents()

    def tearDown(self):
        self.dialog._set_busy(False)
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.processEvents()
        self.settings.sync()
        self.temp.cleanup()

    def test_mouse_and_keyboard_keep_focus_and_prevent_duplicate_requests(self):
        for kind in ("chat", "embedding"):
            for keyboard in (False, True):
                with self.subTest(kind=kind, keyboard=keyboard), \
                        patch.object(self.dialog.tasks, "start", return_value=True) as start:
                    button = getattr(self.dialog, f"{kind}_test_button")
                    button.setFocus()
                    def activate():
                        if keyboard:
                            QTest.keyClick(button, Qt.Key.Key_Space)
                        else:
                            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                        self.app.processEvents()
                    activate()
                    self.assertTrue(self.dialog._busy)
                    self.assertTrue(button.hasFocus())
                    self.assertEqual(button.text(), "测试中…")
                    activate()
                    start.assert_called_once()
                    self.dialog._test_id = "test-task"
                    self.dialog._on_test_finished(True, "模拟连接成功")
                    self.dialog._task_settled("connection")
                    self.assertTrue(button.hasFocus())
                    self.assertFalse(self.dialog._busy)
                    self.assertEqual(button.text(), "测试连接")

    def test_completion_does_not_steal_focus_from_user(self):
        for ok in (False, True):
            with self.subTest(ok=ok):
                self.dialog.chat_test_button.setFocus()
                self.dialog._test_kind = "chat"
                self.dialog._set_busy(True, "chat")
                field = self.dialog._fields["chat/model"]
                field.setFocus()
                self.dialog._on_test_finished(ok, "模拟测试结果")
                self.dialog._test_id = "test-task"
                self.dialog._task_settled("connection")
                self.assertTrue(field.hasFocus())
                self.assertTrue(self.dialog.embedding_test_button.isEnabled())

    def test_cleared_values_are_saved_as_empty(self):
        self.dialog._fields["chat/url"].clear()
        self.dialog._fields["chat/model"].clear()
        self.dialog._secrets["chat/key"].edit.clear()
        self.dialog._fields["embedding/workspace_id"].clear()
        self.dialog._fields["embedding/url"].clear()
        self.dialog._secrets["embedding/key"].edit.clear()
        self.dialog.save()
        self.settings.sync()
        self.assertEqual(self.settings.value("chat/url", ""), "")
        self.assertEqual(self.settings.value("chat/model", ""), "")
        self.assertEqual(self.settings.value("chat/key", ""), "")
        self.assertEqual(self.settings.value("embedding/workspace_id", ""), "")
        self.assertEqual(self.settings.value("embedding/url", ""), "")
        self.assertEqual(self.settings.value("embedding/key", ""), "")

    def test_embedding_fixed_fields_are_read_only(self):
        self.dialog._set_busy(True, "chat")
        self.dialog._set_busy(False)
        for key in ("embedding/model", "embedding/dimensions", "embedding/batch_size"):
            field = self.dialog._fields[key]
            self.assertTrue(field.isReadOnly())
        self.assertEqual(self.dialog._fields["embedding/model"].text(), "text-embedding-v4")
        self.assertEqual(self.dialog._fields["embedding/dimensions"].text(), "1024")
        self.assertEqual(self.dialog._fields["embedding/batch_size"].text(), "10")

    def test_empty_address_never_starts_connection_test(self):
        for kind in ("chat", "embedding"):
            self.dialog._fields[f"{kind}/url"].setText("   ")
            self.dialog._fields["embedding/workspace_id"].setText("workspace")
            with patch.object(self.dialog.tasks, "start") as start:
                self.dialog.run_connection_test(kind)
                start.assert_not_called()
            self.assertEqual(self.dialog._collect()[f"{kind}/url"], "")


if __name__ == "__main__":
    unittest.main()
