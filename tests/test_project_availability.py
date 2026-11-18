import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.projects.project_availability import project_availability
from app.storage.database import Repository


class ProjectAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.version = {"status": "ready", "workspace_path": str(self.root), "source_type": "directory"}

    def test_readable_empty_directory_is_available(self):
        self.assertTrue(project_availability(self.version)["available"])

    def test_permission_denied_is_not_reported_as_missing(self):
        with patch("app.projects.project_availability.os.scandir", side_effect=PermissionError("denied")):
            result = project_availability(self.version)
        self.assertFalse(result["available"])
        self.assertIn("无访问权限", result["availability"])
        self.assertIn("读取权限", result["availability_detail"])

    def test_moved_or_renamed_directory_explains_relocation(self):
        old = self.root / "old"
        old.mkdir()
        old.rename(self.root / "new")
        self.version["workspace_path"] = str(old)
        result = project_availability(self.version)
        self.assertFalse(result["available"])
        self.assertIn("移动、重命名", result["availability_detail"])
        self.assertIn("重新定位", result["availability_detail"])

    def test_zip_copy_missing_explains_reimport(self):
        self.version.update(source_type="zip", workspace_path=str(self.root / "missing"))
        result = project_availability(self.version)
        self.assertIn("ZIP 解压副本", result["availability"])
        self.assertIn("重新导入 ZIP", result["availability_detail"])

    def test_zip_copy_without_archive_is_available(self):
        self.version["source_type"] = "zip"
        self.assertTrue(project_availability(self.version)["available"])

    def test_file_at_directory_path_is_unavailable(self):
        file = self.root / "file"
        file.touch()
        self.version["workspace_path"] = str(file)
        self.assertFalse(project_availability(self.version)["available"])

    def test_other_io_error_has_connection_guidance(self):
        with patch("app.projects.project_availability.os.scandir", side_effect=OSError("device unavailable")):
            result = project_availability(self.version)
        self.assertIn("暂时无法访问", result["availability"])
        self.assertIn("磁盘或网络", result["availability_detail"])

    def test_first_use_and_cleared_history_have_different_messages(self):
        repository = Repository(self.root / "data.sqlite3")
        self.assertIn("首次使用", repository.project_history_empty_message())
        repository.create_project("p", "demo", "directory", str(self.root), "now")
        self.assertIn("历史记录可能已被移除", repository.project_history_empty_message())

    def test_history_rejects_inaccessible_directories(self):
        from app.models import ProjectVersion
        repository = Repository(self.root / "data.sqlite3")
        repository.create_project("p", "demo", "directory", str(self.root), "now")
        repository.create_version(ProjectVersion("v", "p", "demo", 1, "directory", str(self.root),
                                                str(self.root), "hash", "ready", "now"))
        repository.record_project_opened("p", "v", "now")
        with patch("app.projects.project_availability.os.scandir", side_effect=PermissionError("denied")):
            row = repository.list_project_history()[0]
        self.assertFalse(row["available"])
        self.assertIn("无访问权限", row["availability"])
