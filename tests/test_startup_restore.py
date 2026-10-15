import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from main import CodeLensWindow


class StartupRestoreTests(unittest.TestCase):
    def setUp(self):
        self.window = Mock()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.version = {"version_id": "v-old", "project_id": "p", "project_name": "demo",
                        "version_number": 1, "workspace_path": self.temp.name, "status": "ready",
                        "source_type": "directory"}

    def test_existing_path_restores_exact_version(self):
        self.window.repository.last_opened_version.return_value = self.version
        CodeLensWindow._restore_last_project(self.window)
        self.window._open_saved_version.assert_called_once_with("v-old")

    def test_missing_path_opens_history_with_warning_and_relocation(self):
        self.version["workspace_path"] = str(Path(self.temp.name) / "missing")
        self.window.repository.last_opened_version.return_value = self.version
        with patch("ui.project_history.ProjectHistoryDialog") as dialog:
            CodeLensWindow._restore_last_project(self.window)
        self.window._open_saved_version.assert_not_called()
        arguments = dialog.call_args.kwargs
        self.assertIn("路径已失效", arguments["notice"])
        self.assertIn(self.version["workspace_path"], arguments["notice"])
        self.assertEqual(arguments["selected_project_id"], "p")
        self.assertEqual(arguments["relocate_project"], self.window._relocate_history_project)
        dialog.return_value.exec.assert_called_once()

    def test_no_session_keeps_first_run_guide(self):
        self.window.repository.last_opened_version.return_value = None
        CodeLensWindow._restore_last_project(self.window)
        self.window.maybe_show_guide.assert_called_once()
        self.window._open_saved_version.assert_not_called()

    def test_cancel_relocation_does_not_start_import(self):
        self.window.tasks.available = True
        with patch("main.QFileDialog.getExistingDirectory", return_value=""):
            self.assertFalse(CodeLensWindow._relocate_history_project(self.window, {"name": "demo"}))
        self.window._start_import.assert_not_called()
