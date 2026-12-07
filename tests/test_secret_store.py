"""DPAPI 密钥落盘格式与兼容性测试（质量报告 A-03 补充）。"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.storage.database import Repository
from app.storage.secret_store import (
    DPAPI_PREFIX,
    is_protected,
    protect_secret,
    unprotect_secret,
)

WINDOWS_DPAPI = unittest.skipUnless(os.name == "nt", "Windows DPAPI 仅在 Windows 上可用")


class SecretStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "settings.sqlite3"
        self.repository = Repository(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def raw_settings(self) -> dict[str, str]:
        connection = sqlite3.connect(self.path)
        try:
            return {key: value for key, value in connection.execute("SELECT key, value FROM settings")}
        finally:
            connection.close()

    def insert_raw(self, key: str, value: str) -> None:
        with self.repository.connection() as connection:
            connection.execute("INSERT INTO settings(key, value) VALUES (?, ?)", (key, value))

    @WINDOWS_DPAPI
    def test_secrets_are_encrypted_on_disk_and_never_plaintext(self):
        self.repository.save_model_settings({
            "chat/key": "plain-chat-secret",
            "embedding/key": "plain-embedding-secret",
            "chat/url": "https://example.invalid/v1",
        })

        stored = self.raw_settings()

        self.assertTrue(stored["chat/key"].startswith(DPAPI_PREFIX))
        self.assertTrue(stored["embedding/key"].startswith(DPAPI_PREFIX))
        self.assertNotIn("plain-chat-secret", stored["chat/key"])
        self.assertNotIn("plain-embedding-secret", stored["embedding/key"])
        self.assertEqual(stored["chat/url"], "https://example.invalid/v1")
        self.assertEqual(self.repository.load_model_settings()["chat/key"], "plain-chat-secret")
        self.assertEqual(self.repository.load_model_settings()["embedding/key"], "plain-embedding-secret")

    @WINDOWS_DPAPI
    def test_reopen_database_decrypts_with_current_user_credentials(self):
        self.repository.save_model_settings({"chat/key": "round-trip-secret"})
        reopened = Repository(self.path)
        self.assertEqual(reopened.load_model_settings()["chat/key"], "round-trip-secret")

    def test_legacy_plaintext_row_is_still_readable(self):
        self.insert_raw("chat/key", "legacy-plaintext-key")
        self.assertFalse(is_protected("legacy-plaintext-key"))
        self.assertEqual(Repository(self.path).load_model_settings()["chat/key"], "legacy-plaintext-key")

    def test_corrupted_ciphertext_raises_instead_of_returning_dirty_data(self):
        self.insert_raw("chat/key", DPAPI_PREFIX + "invalid")
        with self.assertRaises(RuntimeError):
            Repository(self.path).load_model_settings()

    def test_empty_and_already_protected_values_are_not_double_encrypted(self):
        self.repository.save_model_settings({"chat/key": ""})
        self.assertEqual(self.raw_settings()["chat/key"], "")
        self.assertEqual(protect_secret(""), "")
        if os.name == "nt":
            protected = protect_secret("once-only")
            self.assertTrue(protected.startswith(DPAPI_PREFIX))
            self.assertEqual(protect_secret(protected), protected)
            self.assertEqual(unprotect_secret(protected), "once-only")
        self.assertEqual(unprotect_secret("plain"), "plain")


if __name__ == "__main__":
    unittest.main()
