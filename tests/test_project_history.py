import tempfile
import unittest
from pathlib import Path

from app.storage.database import Repository
from app.models import ProjectVersion


class ProjectHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repository = Repository(self.root / "data.sqlite3")

    def project(self, project_id="p", source_type="directory"):
        workspace = self.root / project_id
        workspace.mkdir()
        source = workspace if source_type == "directory" else self.root / f"{project_id}.zip"
        self.repository.create_project(project_id, project_id, source_type, str(source), "2026-01-01")
        version = ProjectVersion(f"v-{project_id}", project_id, project_id, 1, source_type,
                                 str(source), str(workspace), project_id, "ready", "2026-01-01")
        self.repository.create_version(version)
        return version

    def test_open_time_persists_and_orders_projects(self):
        first = self.project()
        second = self.project("q")
        self.repository.record_project_opened(first.project_id, first.version_id, "2026-01-02T00:00:00+00:00")
        self.repository.record_project_opened(second.project_id, second.version_id, "2026-01-03T00:00:00+00:00")
        reopened = Repository(self.repository.db_path)
        rows = reopened.list_project_history()
        self.assertEqual([row["project_id"] for row in rows], ["q", "p"])
        self.assertEqual(rows[0]["last_opened_at"], "2026-01-03T00:00:00+00:00")

    def test_removal_preserves_files_versions_and_stays_hidden_after_restart(self):
        version = self.project()
        original = version.root / "user.py"
        original.write_text("precious source", encoding="utf-8")
        index = self.root / "index.faiss"
        index.write_bytes(b"index")
        self.repository.record_project_opened("p", version.version_id, "2026-01-02")
        self.repository.remove_project_history("p")
        reopened = Repository(self.repository.db_path)
        self.assertEqual(reopened.list_project_history(), [])
        self.assertEqual(original.read_text(encoding="utf-8"), "precious source")
        self.assertEqual(index.read_bytes(), b"index")
        self.assertIsNotNone(reopened.version_details(version.version_id))
        reopened.record_project_opened("p", version.version_id, "2026-01-03")
        self.assertEqual(len(reopened.list_project_history()), 1)

    def test_missing_workspace_is_unavailable(self):
        version = self.project()
        self.repository.record_project_opened("p", version.version_id, "2026-01-02")
        version.root.rmdir()
        row = self.repository.list_project_history()[0]
        self.assertFalse(row["available"])
        self.assertIsNone(row["version_id"])

    def test_zip_uses_extracted_workspace_even_when_archive_missing(self):
        version = self.project(source_type="zip")
        self.repository.record_project_opened("p", version.version_id, "2026-01-02")
        self.assertFalse(Path(version.source_path).exists())
        self.assertTrue(self.repository.list_project_history()[0]["available"])

    def test_legacy_projects_are_listed_without_invented_open_time(self):
        self.project()
        reopened = Repository(self.repository.db_path)
        row = reopened.list_project_history()[0]
        self.assertIsNone(row["last_opened_at"])
        self.assertTrue(row["available"])

    def test_invalid_version_does_not_create_history(self):
        self.project()
        with self.assertRaises(ValueError):
            self.repository.record_project_opened("p", "missing", "2026-01-02")
        self.assertEqual(self.repository.list_project_history(), [])

    def test_last_opened_version_is_exact_and_survives_restart(self):
        old = self.project()
        newer = ProjectVersion("v-new", "p", "p", 2, "directory", old.source_path,
                               old.workspace_path, "changed", "ready", "2026-01-02")
        self.repository.create_version(newer)
        self.repository.record_project_opened("p", old.version_id, "2026-01-03")
        reopened = Repository(self.repository.db_path)
        self.assertEqual(reopened.last_opened_version()["version_id"], old.version_id)
        self.repository.record_project_opened("p", newer.version_id, "2026-01-04")
        self.assertEqual(reopened.last_opened_version()["version_id"], newer.version_id)

    def test_failed_open_does_not_replace_successful_session(self):
        old = self.project()
        self.repository.record_project_opened("p", old.version_id, "2026-01-03")
        with self.assertRaises(ValueError):
            self.repository.record_project_opened("p", "missing", "2026-01-04")
        self.assertEqual(self.repository.last_opened_version()["version_id"], old.version_id)

    def test_missing_path_is_kept_for_startup_warning(self):
        version = self.project()
        self.repository.record_project_opened("p", version.version_id, "2026-01-03")
        version.root.rmdir()
        saved = self.repository.last_opened_version()
        self.assertEqual(saved["workspace_path"], version.workspace_path)
        self.assertFalse(Path(saved["workspace_path"]).exists())

    def test_removing_last_project_disables_automatic_restore(self):
        version = self.project()
        self.repository.record_project_opened("p", version.version_id, "2026-01-03")
        self.repository.remove_project_history("p")
        self.assertIsNone(Repository(self.repository.db_path).last_opened_version())

    def test_new_database_has_no_session(self):
        self.assertIsNone(self.repository.last_opened_version())

    def test_close_clears_session_but_keeps_history_and_versions(self):
        version = self.project()
        self.repository.record_project_opened("p", version.version_id, "2026-01-03")
        self.repository.clear_last_opened_version()
        reopened = Repository(self.repository.db_path)
        self.assertIsNone(reopened.last_opened_version())
        self.assertEqual(len(reopened.list_project_history()), 1)
        self.assertIsNotNone(reopened.version_details(version.version_id))
        self.assertTrue(version.root.is_dir())
        reopened.record_project_opened("p", version.version_id, "2026-01-04")
        self.assertEqual(reopened.last_opened_version()["version_id"], version.version_id)

    def test_existing_history_can_restore_before_session_key_is_created(self):
        version = self.project()
        self.repository.record_project_opened("p", version.version_id, "2026-01-03")
        with self.repository.connection() as conn:
            conn.execute("DELETE FROM settings WHERE key='session/last_version_id'")
        self.assertEqual(self.repository.last_opened_version()["version_id"], version.version_id)


if __name__ == "__main__":
    unittest.main()
