import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from app.storage.database import Repository
from app.storage.database_reset import backup_and_clear
from app.storage.model_settings import ModelSettings, migrate_model_settings, FIXED_EMBEDDING


class ModelSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = Repository(self.root / "test.sqlite3")
        self.legacy = QSettings(str(self.root / "legacy.ini"), QSettings.Format.IniFormat)
        self.legacy.setValue("chat/key", "fake-secret")
        self.legacy.setValue("embedding/key", "fake-embedding")
        self.legacy.setValue("embedding/workspace_id", "obsolete")
        self.legacy.setValue("guide/seen", True)
        self.legacy.setValue("layout/test", "unchanged")

    def tearDown(self):
        self.legacy.sync()
        self.temp.cleanup()

    def test_migrate_verify_cleanup_and_reopen(self):
        migrate_model_settings(self.repo, self.legacy)
        stored = Repository(self.repo.db_path).load_model_settings()
        self.assertEqual(stored["chat/key"], "fake-secret")
        self.assertEqual(stored["embedding/key"], "fake-embedding")
        self.assertEqual(stored["chat/url"], "")
        for key, value in FIXED_EMBEDDING.items():
            self.assertEqual(stored[key], value)
        self.assertFalse(any(k.startswith(("chat/", "embedding/")) for k in self.legacy.allKeys()))
        self.assertEqual(self.legacy.value("layout/test"), "unchanged")
        self.assertTrue(self.legacy.value("guide/seen", type=bool))
        migrate_model_settings(self.repo, self.legacy)
        self.assertEqual(self.repo.load_model_settings(), stored)

    def test_empty_database_values_override_legacy(self):
        ModelSettings(self.repo).save({"chat/key": "", "chat/url": ""})
        migrate_model_settings(self.repo, self.legacy)
        self.assertEqual(self.repo.load_model_settings()["chat/key"], "")

    def test_write_failure_does_not_remove_legacy(self):
        with patch.object(self.repo, "save_model_settings", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                migrate_model_settings(self.repo, self.legacy)
        self.assertTrue(self.legacy.contains("chat/key"))

    def test_verify_failure_does_not_remove_legacy(self):
        with patch.object(self.repo, "load_model_settings", return_value={}):
            with self.assertRaises(RuntimeError):
                migrate_model_settings(self.repo, self.legacy)
        self.assertTrue(self.legacy.contains("chat/key"))

    def test_unknown_keys_rejected_without_partial_save(self):
        with self.assertRaises(ValueError):
            self.repo.save_model_settings({"chat/key": "fake", "layout/test": "no"})
        self.assertEqual(self.repo.load_model_settings(), {})

    def test_reset_preserves_schema_and_recoverable_backup(self):
        self.repo.create_project("p", "demo", "directory", "demo", "now")
        self.repo.save_model_settings({"chat/key": "fake"})
        with self.repo.connection() as conn:
            before = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
            before = [tuple(row) for row in before]
        backup = backup_and_clear(self.repo.db_path)
        with self.repo.connection() as conn:
            self.assertEqual(before, [tuple(row) for row in conn.execute(
                "SELECT type, name, sql FROM sqlite_master ORDER BY name")])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                self.assertEqual(conn.execute(f'SELECT count(*) FROM "{row[0]}"').fetchone()[0], 0)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        connection = sqlite3.connect(backup)
        try:
            self.assertEqual(connection.execute("SELECT count(*) FROM projects").fetchone()[0], 1)
        finally:
            connection.close()
        self.repo.create_project("new", "demo", "directory", "demo", "now")
