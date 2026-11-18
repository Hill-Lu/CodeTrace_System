from __future__ import annotations

import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.qa.chat_service import build_evidence_context, evidence_level
from app.storage.database import Repository
from app.models import FIXED_LINE_CHUNK_MODE


class CoreWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repository = Repository(self.root / "data.sqlite3")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def project_service(self):
        try:
            from app.projects.project_service import ProjectService
        except ModuleNotFoundError as exc:
            self.skipTest(f"缺少项目依赖：{exc.name}")
        return ProjectService(self.repository, self.root / "storage")

    def test_directory_import_is_versioned_and_reusable(self) -> None:
        project = self.root / "demo"
        project.mkdir()
        (project / "sample.py").write_text(
            "class Greeter:\n    def hello(self, name):\n        return f'Hi {name}'\n",
            encoding="utf-8",
        )
        service = self.project_service()
        first = service.import_directory(project)
        second = service.import_directory(project)

        self.assertEqual(first.status, "ready")
        self.assertGreaterEqual(first.chunk_count, 2)
        self.assertTrue(second.reused)
        self.assertEqual(first.version_id, second.version_id)

    def test_invalid_syntax_falls_back_to_fixed_chunks(self) -> None:
        project = self.root / "broken"
        project.mkdir()
        (project / "broken.py").write_text("def invalid(:\n    pass\n", encoding="utf-8")

        version = self.project_service().import_directory(project)
        chunks = self.repository.list_chunks(version.version_id)

        self.assertTrue(chunks)
        self.assertTrue(all(row["parse_mode"] == FIXED_LINE_CHUNK_MODE for row in chunks))

    def test_zip_path_traversal_is_rejected(self) -> None:
        archive = self.root / "unsafe.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("../escape.py", "print('no')")

        with self.assertRaisesRegex(ValueError, "不安全路径"):
            self.project_service().import_zip(archive)

    def test_zip_reimport_rebuilds_missing_workspace_with_remaining_marker(self):
        import shutil
        archive = self.root / "demo.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("demo/main.py", "def hello():\n    return 1\n")
        service = self.project_service()
        first = service.import_zip(archive)
        marker = first.root.parent / ".extract_complete"
        self.assertTrue(marker.exists())
        shutil.rmtree(first.root)
        second = service.import_zip(archive)
        self.assertTrue((second.root / "main.py").is_file())
        self.assertEqual(second.version_id, first.version_id)

    def test_chat_evidence_and_persistence(self) -> None:
        row = {
            "chunk_id": "chunk-1", "relative_path": "main.py", "start_line": 1,
            "end_line": 2, "node_type": "function", "symbol_name": "add",
            "content": "def add(a, b):\n    return a + b\n",
        }
        context, evidence = build_evidence_context([row], {"chunk-1": 0.82})

        self.assertIn("[证据 1]", context)
        self.assertEqual(evidence[0]["path"], "main.py")
        self.assertEqual(evidence_level(0.82)[0], "高")

        conversation_id, message_id = str(uuid4()), str(uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.repository.create_conversation(conversation_id, "project-1", now)
        self.repository.save_message(message_id, conversation_id, "assistant", "测试回答", now)
        self.repository.save_evidences([(str(uuid4()), message_id, "chunk-1", "[1] main.py:1-2")])
        self.repository.save_evidence_score(str(uuid4()), message_id, 0.82, "高", "检索结果与问题高度相关")
        with self.repository.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM evidences").fetchone()["n"], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM evidence_scores").fetchone()["n"], 1)


if __name__ == "__main__":
    unittest.main()
