import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest import TestCase
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication, QWidget
from app.runtime.task_control import TaskController
from ui.update_manager import UpdateManager
from tests.test_updates import manifest


class UpdateUiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.tasks = TaskController(self.window)
        self.window._closing = False
        self.window.settings = MagicMock()
        self.manager = UpdateManager(self.window)
        self.manager.manual = True

    def tearDown(self):
        self.window.close()

    def test_download_starts_if_job_settled_inside_modal(self):
        download, ignore, later = object(), object(), object()
        message = MagicMock()
        message.addButton.side_effect = [download, ignore, later]
        message.clickedButton.return_value = download
        self.manager.jobs.state = "running"
        self.manager.jobs.thread = object()
        def settle_inside_modal():
            self.manager.jobs.state = "idle"
            self.manager.jobs.thread = None
        message.exec.side_effect = settle_inside_modal
        # Keep the 1.0.0 -> 1.0.1 fixture independent of the current release.
        with patch("ui.update_manager.VERSION", "1.0.0"), patch("ui.update_manager.QMessageBox", return_value=message), patch("ui.update_manager.QTimer.singleShot") as schedule:
            self.manager._result("update-check", "success", {"manifest": manifest({"CodeTraceApp.exe": b"app"}), "envelope": b"{}", "download_size": 3})
            self.assertFalse(self.manager.download_pending)
            schedule.assert_called_once_with(0, self.manager.download)

    def test_no_close_or_restart_while_business_task_busy(self):
        self.manager.restart_pending = True
        self.window.tasks.thread = object()
        self.window.close = MagicMock()
        self.manager._business_settled()
        self.window.close.assert_not_called()
        self.assertTrue(self.manager.restart_pending)
        self.window.tasks.thread = None

    def test_closing_suppresses_update_dialogs(self):
        self.window._closing = True
        with patch("ui.update_manager.QMessageBox") as message:
            self.manager._result("update-download", "failed", "network")
            message.information.assert_not_called()
