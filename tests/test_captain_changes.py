import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from main import CodeLensWindow
from app.storage.database import Repository
from ui.application_icon import application_icon
from app.runtime import windows_support


class CaptainChangesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = QSettings(str(Path(self.temp.name)/'settings.ini'), QSettings.Format.IniFormat)
        self.settings.setValue('guide/seen', True)
        self.settings.setValue('embedding/wizard_seen', 'true')
        repository = Repository(Path(self.temp.name)/'test.sqlite3')
        with patch('main.QSettings', return_value=self.settings), patch('main.Repository', return_value=repository), patch('main.QTimer.singleShot'):
            self.window = CodeLensWindow()
        self.window.resize(1920, 1080)
        self.window.show()
        self.app.processEvents()
        self.splitter = self.window.main_splitter
        self.splitter.setSizes([320, 800, 520])
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.settings.sync()
        self.temp.cleanup()

    def drag(self, handle, delta):
        self.splitter.begin_cascade_drag(handle)
        position = self.splitter._drag_start_x + delta
        self.splitter.preview_cascade_drag(position)
        self.splitter.finish_cascade_drag(position)
        self.app.processEvents()

    def check_collapse_and_restore(self, handle, direction, target):
        before = self.splitter.sizes()
        minimum = self.window.panel_minimum_widths()
        delta = before[target] - minimum[target] + 50
        if (handle, direction) in ((1, 1), (2, -1)):
            delta += before[1] - minimum[1]
        self.drag(handle, direction * delta)
        self.assertFalse(self.window.panel_widgets[target].isVisible())
        self.assertEqual(self.splitter.sizes()[target], 0)
        self.assertFalse(self.window.panel_buttons[target].isChecked())
        self.assertEqual(self.window._panel_widths[target], before[target])
        self.assertGreaterEqual(self.splitter.sizes()[1], minimum[1])
        other = 2 if target == 0 else 0
        self.assertTrue(self.window.panel_widgets[other].isVisible())
        self.window.panel_buttons[target].click()
        self.app.processEvents()
        self.assertTrue(self.window.panel_widgets[target].isVisible())
        self.assertTrue(self.window.panel_buttons[target].isChecked())
        self.assertGreaterEqual(self.splitter.sizes()[target], minimum[target])
        self.assertLessEqual(abs(self.splitter.sizes()[target] - before[target]), 10)

    def test_left_handle_left_hides_directory(self):
        self.check_collapse_and_restore(1, -1, 0)

    def test_right_handle_right_hides_chat(self):
        self.check_collapse_and_restore(2, 1, 2)

    def test_left_handle_right_cascades_to_chat(self):
        self.check_collapse_and_restore(1, 1, 2)

    def test_right_handle_left_cascades_to_directory(self):
        self.check_collapse_and_restore(2, -1, 0)

    def test_minimum_width_does_not_collapse_without_overshoot(self):
        sizes = self.splitter.sizes()
        minimum = self.window.panel_minimum_widths()
        self.drag(1, minimum[0] - sizes[0] - 10)
        self.assertTrue(self.window.panel_widgets[0].isVisible())
        self.assertGreaterEqual(self.splitter.sizes()[0], minimum[0])

    def test_hidden_other_side_stays_hidden_during_drag(self):
        self.window.panel_buttons[2].click()
        self.drag(1, 60)
        self.assertFalse(self.window.panel_widgets[2].isVisible())
        self.assertEqual(self.splitter.sizes()[2], 0)

    def test_both_sides_can_collapse_and_restore(self):
        self.drag(1, -2000)
        self.drag(2, 2000)
        self.assertEqual(self.splitter.sizes()[::2], [0, 0])
        for target in (0, 2):
            self.window.panel_buttons[target].click()
        self.app.processEvents()
        self.assertTrue(all(w.isVisible() for w in self.window.panel_widgets))
        self.assertTrue(all(s > 0 for s in self.splitter.sizes()))

    def test_chunk_toggle_remains_independent(self):
        self.drag(1, -2000)
        self.window.panel_buttons[1].click()
        self.app.processEvents()
        self.assertEqual(self.window.code_splitter.sizes()[1], 0)
        self.assertTrue(self.window.panel_widgets[1].isVisible())
        self.window.panel_buttons[1].click()
        self.app.processEvents()
        self.assertGreater(self.window.code_splitter.sizes()[1], 0)

    def test_name_and_icon(self):
        self.assertEqual(self.window.windowTitle(), 'CodeTrace')
        image = application_icon()
        self.assertFalse(image.isNull())
        self.assertTrue(any(s.width() >= 128 for s in image.availableSizes()))

    def test_windows_taskbar_identity(self):
        shell = Mock()
        shell.SetCurrentProcessExplicitAppUserModelID.return_value = 0
        with patch.object(windows_support.ctypes.windll, 'shell32', shell):
            windows_support.set_taskbar_identity()
        shell.SetCurrentProcessExplicitAppUserModelID.assert_called_once_with('CodeTrace.Desktop')

if __name__ == '__main__':
    unittest.main()
