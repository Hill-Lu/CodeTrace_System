from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.storage.database import Repository, SCHEMA
from app.retrieval.embedding_service import EmbeddingService, chunk_text
from app.models import CodeChunk, EmbeddingResult, EMBEDDING_TEXT_VERSION
from app.projects.project_service import ProjectService
from app.retrieval.vector_service import VectorService


class EmbeddingTextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repository = Repository(self.root / "data.sqlite3")
        project = self.root / "demo"
        project.mkdir()
        (project / "sample.py").write_text(
            "class Greeter:\n    def hello(self):\n        return '你好'\n", encoding="utf-8",
        )
        self.version = ProjectService(self.repository, self.root).import_directory(project)
        self.rows = self.repository.list_chunks(self.version.version_id)

    def tearDown(self):
        self.temp.cleanup()

    def test_database_dict_and_dataclass_include_identical_source_and_symbols(self):
        row = next(row for row in self.rows if row["symbol_name"] == "hello")
        values = dict(row)
        dataclass = CodeChunk(**{field: values[field] for field in CodeChunk.__dataclass_fields__})
        expected = chunk_text(values)
        self.assertEqual(chunk_text(row), expected)
        self.assertEqual(chunk_text(dataclass), expected)
        self.assertIn("符号名称：hello", expected)
        self.assertIn("父级符号：Greeter", expected)
        self.assertIn(row["content"], expected)

    def test_actual_embedding_request_contains_database_source(self):
        client = Mock()
        client.embeddings.create.return_value = SimpleNamespace(data=[
            SimpleNamespace(index=i, embedding=[1.0, 0.0]) for i in range(len(self.rows))
        ])
        service = EmbeddingService(client_factory=lambda **kwargs: client)
        result = service.embed_chunks(self.rows, "test-key", "https://example.invalid", dimensions=2)
        texts = client.embeddings.create.call_args.kwargs["input"]
        for row, text, vector in zip(self.rows, texts, result):
            self.assertIn(row["content"], text)
            self.assertIn(row["symbol_name"], text)
            self.assertEqual(vector.chunk_id, row["chunk_id"])
            self.assertEqual(vector.chunk_hash, row["chunk_hash"])

    def test_optional_symbols_and_source_limit(self):
        row = dict(self.rows[0], symbol_name=None, parent_symbol=None, content="x" * 32000 + "TRAILER")
        text = chunk_text(row)
        self.assertIn("符号名称：未命名", text)
        self.assertIn("父级符号：无", text)
        self.assertTrue(text.endswith("x" * 32000))
        self.assertNotIn("TRAILER", text)
        del row["content"]
        with self.assertRaises(KeyError):
            chunk_text(row)  # 不允许必需的源码字段缺失后悄悄退化成纯元数据。

    def test_legacy_schema_is_migrated_once_without_losing_rows(self):
        path = self.root / "legacy.sqlite3"
        legacy_schema = SCHEMA.replace(" text_version INTEGER NOT NULL DEFAULT 0,", "")
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.executescript(legacy_schema)
            # 复制真实项目元数据，模拟升级前的持久化数据库。
            with self.repository.connection() as current:
                project = current.execute("SELECT * FROM projects").fetchone()
                version = current.execute("SELECT * FROM project_versions").fetchone()
            conn.execute("INSERT INTO projects VALUES (" + ",".join("?" for _ in project) + ")", tuple(project))
            conn.execute("INSERT INTO project_versions VALUES (" + ",".join("?" for _ in version) + ")", tuple(version))
            conn.execute("INSERT INTO vector_indexes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         ("old-index", self.version.version_id, "model", 2, "old.faiss", 2, "ready", None, "now"))
        migrated = Repository(path)
        Repository(path)  # 再启动不会重复迁移或清空数据。
        self.assertIsNone(migrated.find_ready_vector_index(self.version.version_id, "model", 2))
        old = migrated.find_outdated_vector_index(self.version.version_id, "model", 2)
        self.assertEqual(old["index_id"], "old-index")
        self.assertEqual(old["text_version"], 0)
        self.assertIsNotNone(migrated.version_details(self.version.version_id))

    def test_old_index_is_rejected_then_rebuilt_and_reused(self):
        vectors = VectorService(self.root / "storage", self.repository)
        embeddings = [EmbeddingResult(row["chunk_id"], row["chunk_hash"], [1.0, 0.0], "model", 2)
                      for row in self.rows]
        # 使用程序支持的 JSON 后备路径，避免测试依赖本机 FAISS 安装。
        with patch.dict("sys.modules", {"faiss": None}):
            old = vectors.build_index(self.version.version_id, embeddings, "model", 2)
            with self.repository.connection() as conn:
                conn.execute("UPDATE vector_indexes SET text_version=0 WHERE index_id=?", (old.index_id,))
            with self.assertRaisesRegex(ValueError, "旧索引.*生成向量"):
                vectors.search(self.version.version_id, [1.0, 0.0], model="model", dimensions=2)
            rebuilt = vectors.build_index(self.version.version_id, embeddings, "model", 2)
            self.assertNotEqual(old.index_id, rebuilt.index_id)
            ready = self.repository.find_ready_vector_index(self.version.version_id, "model", 2)
            self.assertEqual(ready["text_version"], EMBEDDING_TEXT_VERSION)
            self.assertIsNone(self.repository.find_outdated_vector_index(self.version.version_id, "model", 2))
            self.assertTrue(vectors.search(self.version.version_id, [1.0, 0.0], model="model", dimensions=2))
            reopened = VectorService(self.root / "storage", Repository(self.repository.db_path))
            self.assertEqual(reopened.build_index(self.version.version_id, embeddings, "model", 2).index_id,
                             rebuilt.index_id)
        self.assertEqual(len(self.repository.list_chunks(self.version.version_id)), len(self.rows))


if __name__ == "__main__":
    unittest.main()
