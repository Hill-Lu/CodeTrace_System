from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from app.storage.database import Repository
from main import CodeLensWindow
from ui.appearance_dialog import AppearanceDialog
from ui.chat_panel import _MarkdownView
from ui.theme import (PRESETS, apply_application_theme, current_colors, load_theme,
                      normalize_theme, save_theme)


class ThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = QSettings(str(Path(self.temp.name) / "settings.ini"), QSettings.Format.IniFormat)
        self.settings.setValue("embedding/wizard_seen", "true")
        self.settings.setValue("guide/seen", True)
        self.apply = lambda theme: apply_application_theme(self.app, theme)

    def tearDown(self):
        self.apply(normalize_theme({}))
        self.settings.sync()
        self.temp.cleanup()

    def test_preview_cancel_apply_and_reload(self):
        dialog = AppearanceDialog(self.settings, self.apply)
        dialog.presets.setCurrentIndex(dialog.presets.findData("dark"))
        self.assertEqual(current_colors()["canvas"], PRESETS["dark"][1]["canvas"])
        self.assertEqual(load_theme(self.settings)["preset"], "light")
        dialog.reject()
        self.assertEqual(current_colors()["canvas"], PRESETS["light"][1]["canvas"])
        dialog = AppearanceDialog(self.settings, self.apply)
        dialog.presets.setCurrentIndex(dialog.presets.findData("ocean"))
        dialog.set_color("accent", "#E0B040")
        dialog.save()
        dialog.set_color("accent", "#FF0000")
        dialog.reject()
        self.assertEqual(current_colors()["accent"], "#E0B040")
        reloaded = QSettings(self.settings.fileName(), QSettings.Format.IniFormat)
        self.assertEqual(load_theme(reloaded)["colors"]["accent"], "#E0B040")
        reopened = AppearanceDialog(reloaded, self.apply)
        self.assertEqual(reopened.draft["colors"]["accent"], "#E0B040")
        reopened.reset_preset()
        self.assertEqual(reopened.draft["colors"], PRESETS["ocean"][1])
        reopened.reject()

    def test_invalid_settings_fall_back(self):
        for value in ("bad json", "null", '{"preset": [], "colors": null}',
                      '{"colors":{"text":"invalid"}}'):
            with self.subTest(value=value):
                self.settings.setValue("appearance/theme", value)
                self.assertEqual(load_theme(self.settings), normalize_theme({}))

    def test_window_presets_and_existing_markdown(self):
        repository = Repository(Path(self.temp.name) / "test.sqlite3")
        save_theme(self.settings, normalize_theme({"preset": "dark"}))
        with patch("main.QSettings", return_value=self.settings), patch("main.Repository", return_value=repository):
            window = CodeLensWindow()
        try:
            self.assertEqual(current_colors()["canvas"], PRESETS["dark"][1]["canvas"])
            window.code_view.setPlainText("def 示例():\n    return 123\n")
            window.highlighter.set_language("python")
            window.chat_panel.add_user("这个函数有什么作用？")
            window.chat_panel.add_assistant("返回 **123**。\n\n```python\nreturn 123\n```", "高", "相关证据", 0.9)
            body = window.chat_panel.findChild(_MarkdownView)
            original = body.toPlainText()
            window.show()
            for preset in PRESETS:
                with self.subTest(preset=preset):
                    window._apply_theme(normalize_theme({"preset": preset}))
                    self.app.processEvents()
                    self.assertEqual(body.toPlainText(), original)
                    self.assertEqual(window.code_view.palette().color(QPalette.ColorRole.Base).name().upper(),
                                     PRESETS[preset][1]["editor"])
                    self.assertEqual(window.highlighter._keyword_format.foreground().color().name().upper(),
                                     PRESETS[preset][1]["keyword"])
                    self.assertFalse(window.grab().isNull())
        finally:
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
