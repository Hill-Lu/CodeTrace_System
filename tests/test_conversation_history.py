"""成员 B：聊天历史与项目、版本关联的回归测试。

数据层覆盖会话隔离、排序、回放和旧库迁移；界面层覆盖打开项目、切换版本时
加载对应会话且不残留上一段记录。
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QTextBrowser

from app.storage.database import SCHEMA, Repository
from app.projects.project_service import ProjectService
from main import CodeLensWindow
from ui.chat_panel import ChatPanel, UserBubble, format_question_time


def _stamp(minutes: int = 0) -> str:
    base = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    return (base + timedelta(minutes=minutes)).isoformat()


class ConversationStoreTests(unittest.TestCase):
    """数据层：会话与消息的写入、隔离、排序、回放与旧库迁移。"""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repository = Repository(self.root / "data.sqlite3")
        self._project("p1", "项目甲")
        self._project("p2", "项目乙")
        self._version("v1", "p1", 1)
        self._version("v2", "p1", 2)
        self._version("v3", "p2", 1)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _project(self, project_id: str, name: str) -> None:
        with self.repository.connection() as conn:
            conn.execute(
                "INSERT INTO projects (project_id, name, source_type, source_path, created_at, updated_at, "
                "current_version_id) VALUES (?, ?, 'directory', ?, ?, ?, NULL)",
                (project_id, name, str(self.root), _stamp(), _stamp()))

    def _version(self, version_id: str, project_id: str, number: int) -> None:
        with self.repository.connection() as conn:
            conn.execute(
                "INSERT INTO project_versions (version_id, project_id, version_number, source_type, source_path, "
                "workspace_path, content_hash, status, error_message, imported_at) "
                "VALUES (?, ?, ?, 'directory', ?, ?, ?, 'ready', NULL, ?)",
                (version_id, project_id, number, str(self.root), str(self.root),
                 f"hash-{version_id}", _stamp()))

    def _chunk(self, chunk_id: str, version_id: str) -> None:
        file_id = f"file-{chunk_id}"
        with self.repository.connection() as conn:
            conn.execute(
                "INSERT INTO files (file_id, version_id, relative_path, absolute_path, language, extension, "
                "size_bytes, sha256, encoding, parse_status, error_message) "
                "VALUES (?, ?, 'demo.py', ?, 'python', '.py', 20, ?, 'utf-8', 'parsed', NULL)",
                (file_id, version_id, str(self.root / "demo.py"), f"sha-{chunk_id}"))
            conn.execute(
                "INSERT INTO code_chunks (chunk_id, file_id, chunk_index, node_type, symbol_name, parent_symbol, "
                "start_line, end_line, start_column, end_column, content, chunk_hash, parse_mode, created_at) "
                "VALUES (?, ?, 0, 'function', 'hello', NULL, 3, 9, 0, 0, 'def hello(): ...', ?, '结构化分块', ?)",
                (chunk_id, file_id, f"chunk-{chunk_id}", _stamp()))

    def _answer(self, conversation_id: str, project_id: str, version_id: str, question: str,
                answer: str, minutes: int = 0, chunk_id: str | None = None) -> str:
        evidence = [] if chunk_id is None else [
            {"chunk_id": chunk_id, "number": 1, "path": "demo.py", "start_line": 3, "end_line": 9}]
        assessment = {"version_id": version_id}
        if chunk_id is not None:
            assessment.update({
                "query_plan": {"aspects": [
                    {"aspect_id": "a1", "text": "位置", "weight": 1.0}]},
                "reliability": {"score": 0.8, "level": "高", "aspects": [
                    {"aspect_id": "a1", "status": "covered"}]},
                "analyses": {chunk_id: {"evidence_role": "direct", "evidence_score": 0.9}},
            })
        return self.repository.save_completed_answer(
            conversation_id, project_id, question, answer, evidence, 0.82, "高", "证据说明",
            _stamp(minutes), assessment=assessment, version_id=version_id)

    def test_conversations_are_isolated_by_project_and_version(self) -> None:
        self._answer("c1", "p1", "v1", "问题一", "回答一")
        self._answer("c2", "p1", "v2", "问题二", "回答二")
        self._answer("c3", "p2", "v3", "问题三", "回答三")

        self.assertEqual([row["conversation_id"] for row in self.repository.list_conversations("p1", "v1")], ["c1"])
        self.assertEqual([row["conversation_id"] for row in self.repository.list_conversations("p1", "v2")], ["c2"])
        self.assertEqual([row["conversation_id"] for row in self.repository.list_conversations("p2", "v3")], ["c3"])
        # 项目甲的会话不会出现在项目乙，也不会出现在不属于它的版本下。
        self.assertEqual(self.repository.list_conversations("p2", "v1"), [])
        self.assertEqual(self.repository.list_conversations("p1", "v3"), [])

    def test_latest_conversation_follows_latest_activity(self) -> None:
        self._answer("c1", "p1", "v1", "问题一", "回答一", minutes=0)
        self._answer("c2", "p1", "v1", "问题二", "回答二", minutes=10)
        self.assertEqual(self.repository.latest_conversation("p1", "v1")["conversation_id"], "c2")

        # 继续追问会刷新活跃时间，默认恢复的会话随之改变。
        self._answer("c1", "p1", "v1", "问题三", "回答三", minutes=20)
        self.assertEqual(self.repository.latest_conversation("p1", "v1")["conversation_id"], "c1")

    def test_conversation_summary_reports_preview_and_message_count(self) -> None:
        self._answer("c1", "p1", "v1", "这个函数做什么？", "回答", minutes=5)
        summary = self.repository.list_conversations("p1", "v1")[0]
        self.assertEqual(summary["preview"], "这个函数做什么？")
        self.assertEqual(summary["message_count"], 2)
        self.assertEqual(summary["updated_at"], _stamp(5))
        self.assertEqual(summary["version_id"], "v1")

    def test_transcript_keeps_order_identity_evidence_and_reliability(self) -> None:
        self._chunk("chunk-1", "v1")
        self._answer("c1", "p1", "v1", "问题一", "回答一", chunk_id="chunk-1")

        transcript = self.repository.conversation_transcript("c1")

        self.assertEqual([message["role"] for message in transcript], ["user", "assistant"])
        self.assertEqual(transcript[0]["content"], "问题一")
        self.assertEqual(transcript[1]["content"], "回答一")
        self.assertEqual(transcript[1]["score"]["level"], "高")
        self.assertEqual(transcript[1]["score"]["score"], 0.82)
        evidence = transcript[1]["evidences"][0]
        self.assertEqual(evidence["chunk_id"], "chunk-1")
        self.assertEqual((evidence["start_line"], evidence["end_line"]), (3, 9))
        self.assertTrue(evidence["available"])

    def test_transcript_keeps_unresolvable_evidence(self) -> None:
        self._answer("c1", "p1", "v1", "问题", "回答", chunk_id="chunk-gone")
        evidence = self.repository.conversation_transcript("c1")[1]["evidences"][0]
        self.assertEqual(evidence["chunk_id"], "chunk-gone")
        self.assertFalse(evidence["available"])
        self.assertEqual(evidence["path"], "")

    def test_transcript_restores_evidence_role_and_support(self) -> None:
        self._chunk("chunk-1", "v1")
        self.repository.save_completed_answer(
            "c1", "p1", "问题", "回答 [1]",
            [{"chunk_id": "chunk-1", "number": 1, "path": "demo.py", "start_line": 3, "end_line": 9}],
            0.8, "高", "说明", _stamp(),
            assessment={"version_id": "v1",
                        "analyses": {"chunk-1": {"evidence_role": "direct", "evidence_score": 0.77}}},
            version_id="v1")

        evidence = self.repository.conversation_transcript("c1")[1]["evidences"][0]

        self.assertEqual(evidence["role"], "direct")
        self.assertEqual(evidence["support_score"], 0.77)

    def test_appending_answer_marks_conversation_as_most_recent(self) -> None:
        self._answer("c1", "p1", "v1", "问题一", "回答一", minutes=0)
        self._answer("c2", "p1", "v1", "问题二", "回答二", minutes=1)
        summary = self.repository.list_conversations("p1", "v1")[0]
        self.assertEqual(summary["conversation_id"], "c2")
        self.assertEqual(summary["preview"], "问题二")

    TABLES = ("conversations", "messages", "evidences", "evidence_scores",
              "answer_assessments", "answer_aspects", "evidence_assessments",
              "assessment_failures")

    def _table_counts(self) -> dict[str, int]:
        with self.repository.connection() as conn:
            return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in self.TABLES}

    def _seed_failure(self) -> None:
        with self.repository.connection() as conn:
            conn.execute(
                "INSERT INTO assessment_failures (failure_id, run_id, version_id, source, model, "
                "batch_id, chunk_id, stage, reason_code, reason, exception_type, http_status, created_at) "
                "VALUES ('f1', 'run-1', 'v1', 'evidence', 'm', 'b1', 'chunk-1', 'assess', "
                "'request_error', 'detail', NULL, NULL, ?)", (_stamp(),))

    def test_delete_conversation_removes_only_its_own_rows(self) -> None:
        self._chunk("chunk-1", "v1")
        self._answer("c1", "p1", "v1", "问题一", "回答一", chunk_id="chunk-1")
        self._answer("c2", "p1", "v1", "问题二", "回答二", minutes=5)
        self._seed_failure()

        counts = self.repository.delete_conversation("c1", "p1", "v1")

        self.assertEqual(counts["conversations"], 1)
        self.assertEqual(counts["messages"], 2)
        self.assertEqual(counts["evidences"], 1)
        self.assertEqual(counts["evidence_scores"], 1)
        self.assertEqual(counts["answer_assessments"], 1)
        self.assertEqual(counts["answer_aspects"], 1)
        self.assertEqual(counts["evidence_assessments"], 1)
        self.assertEqual(self.repository.conversation_transcript("c1"), [])
        self.assertEqual([row["conversation_id"] for row in
                          self.repository.list_conversations("p1", "v1")], ["c2"])
        # 其他会话的消息与引用全部保留。
        remaining = self.repository.conversation_transcript("c2")
        self.assertEqual([message["role"] for message in remaining], ["user", "assistant"])
        # 评估失败诊断不在会话链上，按版本共用，不能被这条会话的删除带走。
        self.assertEqual([row["failure_id"] for row in
                          self.repository.list_assessment_failures(version_id="v1")], ["f1"])
        # 重新打开数据库（模拟重启）后删除结果仍在，已删会话不会恢复。
        reopened = Repository(self.repository.db_path)
        self.assertEqual(reopened.conversation_transcript("c1"), [])
        self.assertEqual([row["conversation_id"] for row in
                          reopened.list_conversations("p1", "v1")], ["c2"])

    def test_delete_conversation_rolls_back_when_any_table_fails(self) -> None:
        self._chunk("chunk-1", "v1")
        self._answer("c1", "p1", "v1", "问题一", "回答一", chunk_id="chunk-1")
        before = self._table_counts()
        with self.repository.connection() as conn:
            conn.execute("CREATE TRIGGER fail_messages_delete BEFORE DELETE ON messages "
                         "BEGIN SELECT RAISE(ABORT, 'test'); END")

        with self.assertRaises(sqlite3.IntegrityError):
            self.repository.delete_conversation("c1", "p1", "v1")

        # 证据先删、消息最后删；消息删除失败必须让整次删除回滚。
        self.assertEqual(self._table_counts(), before)
        self.assertEqual(len(self.repository.conversation_transcript("c1")), 2)

    def test_delete_conversation_refuses_foreign_project_or_version(self) -> None:
        self._answer("c1", "p1", "v1", "问题一", "回答一")
        before = self._table_counts()

        with self.assertRaises(ValueError):
            self.repository.delete_conversation("c1", "p2", "v1")
        with self.assertRaises(ValueError):
            self.repository.delete_conversation("c1", "p1", "v2")

        self.assertEqual(self._table_counts(), before)
        self.assertEqual(len(self.repository.conversation_transcript("c1")), 2)

    def test_legacy_conversations_are_backfilled_only_when_unambiguous(self) -> None:
        path = self.root / "legacy.sqlite3"
        connection = sqlite3.connect(path)
        try:
            connection.executescript(SCHEMA)
            # 还原旧版结构：会话表没有版本与活跃时间字段。
            connection.execute("DROP TABLE conversations")
            connection.execute(
                "CREATE TABLE conversations (conversation_id TEXT PRIMARY KEY, project_id TEXT, "
                "created_at TEXT NOT NULL)")
            connection.execute(
                "INSERT INTO projects (project_id, name, source_type, source_path, created_at, updated_at, "
                "current_version_id) VALUES ('p1','项目甲','directory','x',?,?,NULL)", (_stamp(), _stamp()))
            for version_id, number in (("v1", 1), ("v2", 2)):
                connection.execute(
                    "INSERT INTO project_versions (version_id, project_id, version_number, source_type, source_path, "
                    "workspace_path, content_hash, status, error_message, imported_at) "
                    "VALUES (?, 'p1', ?, 'directory', 'x', 'x', ?, 'ready', NULL, ?)",
                    (version_id, number, f"hash-{version_id}", _stamp()))
            connection.executemany("INSERT INTO conversations VALUES (?, ?, ?)", [
                ("c-single", "p1", _stamp()),
                ("c-mixed", "p1", _stamp()),
                ("c-unknown", "p1", _stamp())])
            connection.executemany("INSERT INTO messages VALUES (?, ?, ?, ?, ?)", [
                ("m1", "c-single", "assistant", "回答一", _stamp()),
                ("m2", "c-mixed", "assistant", "回答二", _stamp()),
                ("m3", "c-mixed", "assistant", "回答三", _stamp()),
                ("m4", "c-unknown", "assistant", "回答四", _stamp())])
            connection.executemany("INSERT INTO answer_assessments VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
                ("m1", "v1", "reliability-v1", "full", 0.8, "高", "{}", _stamp()),
                ("m2", "v1", "reliability-v1", "full", 0.8, "高", "{}", _stamp()),
                ("m3", "v2", "reliability-v1", "full", 0.8, "高", "{}", _stamp())])
            connection.commit()
        finally:
            connection.close()

        repository = Repository(path)
        with repository.connection() as conn:
            versions = dict(conn.execute("SELECT conversation_id, version_id FROM conversations"))
            missing_updated = conn.execute(
                "SELECT COUNT(*) FROM conversations WHERE updated_at IS NULL").fetchone()[0]
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(conversations)")}

        self.assertTrue({"version_id", "updated_at"} <= columns)
        self.assertEqual(versions["c-single"], "v1")   # 全部回答指向同一版本，可以安全回填
        self.assertIsNone(versions["c-mixed"])          # 跨版本会话不猜测归属
        self.assertIsNone(versions["c-unknown"])        # 没有评估记录的旧会话保持未关联
        self.assertEqual(missing_updated, 0)            # 旧记录补齐活跃时间，排序仍然可用
        self.assertEqual([row["conversation_id"] for row in repository.list_conversations("p1", "v1")],
                         ["c-single"])
        self.assertEqual({row["conversation_id"] for row in repository.list_unlinked_conversations("p1")},
                         {"c-mixed", "c-unknown"})


class ConversationHistoryUiTests(unittest.TestCase):
    """界面层：打开项目与切换版本时加载正确会话，不残留上一段记录。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.repository = Repository(root / "ui.sqlite3")
        project = root / "demo"
        project.mkdir()
        (project / "sample.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
        service = ProjectService(self.repository, root / "storage")
        self.first = service.import_directory(project)
        # 内容变化会生成第二个版本，用来验证同项目不同版本互不串历史。
        (project / "sample.py").write_text("def hello(name):\n    return name\n", encoding="utf-8")
        self.second = service.import_directory(project)
        self.assertEqual(self.first.version_id != self.second.version_id, True)

        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        settings.setValue("guide/seen", True)
        with patch("main.QSettings", return_value=settings), patch("main.Repository", return_value=self.repository):
            self.window = CodeLensWindow()
        self.settings = settings

    def tearDown(self) -> None:
        # 窗口及其延迟初始化定时器必须先结束，否则会拖到其它测试的
        # processEvents 里执行，此时临时目录已经删除。
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.settings.sync()
        self.temp.cleanup()

    def _answer(self, conversation_id: str, version_id: str, question: str, answer: str) -> None:
        self.repository.save_completed_answer(
            conversation_id, self.first.project_id, question, answer, [], 0.8, "高", "说明",
            _stamp(), assessment={"version_id": version_id}, version_id=version_id)

    def _feed_texts(self) -> list[str]:
        texts: list[str] = []
        for row in self.window.chat_panel._rows:
            texts.extend(label.text() for label in row.findChildren(QLabel) if label.text())
            texts.extend(view.toPlainText() for view in row.findChildren(QTextBrowser))
        return texts

    def _menu_labels(self) -> list[str]:
        return [action.text() for action in self.window.chat_panel.history_button.menu().actions()]

    def test_history_evidence_keeps_role_and_marks_unavailable(self) -> None:
        items = ChatPanel._history_evidence_items([
            {"chunk_id": "c1", "path": "demo.py", "absolute_path": "C:/demo.py", "symbol": "login",
             "start_line": 2, "end_line": 6, "available": True, "role": "direct", "support_score": 0.77},
            {"chunk_id": "gone", "path": "", "available": False, "role": None, "support_score": None},
        ])

        self.assertEqual(items[0]["evidence_role"], "direct")
        self.assertEqual(items[0]["final_score"], 0.77)
        self.assertNotIn("historical", items[0])
        # 没有评估记录的引用不显示 0 分支持度，但仍保留卡片并说明无法定位。
        self.assertTrue(items[1]["historical"])
        self.assertEqual(items[1]["absolute_path"], "")
        self.assertTrue(items[1]["unavailable_reason"])

    def test_opening_version_restores_its_conversation(self) -> None:
        self._answer("chat-v1", self.first.version_id, "问题一", "回答一")

        self.assertTrue(self.window._open_saved_version(self.first.version_id))

        self.assertEqual(self.window.current_conversation_id, "chat-v1")
        texts = self._feed_texts()
        self.assertIn("问题一", texts)
        self.assertIn("回答一", texts)
        # 历史回放同样带发送时间，悬停即可看到（与保存时间一致）。
        bubble = self.window.chat_panel.findChildren(UserBubble)[0]
        self.assertEqual(bubble.time_label.text(), format_question_time(_stamp()))

    def test_switching_version_clears_previous_conversation(self) -> None:
        self._answer("chat-v1", self.first.version_id, "问题一", "回答一")
        self._answer("chat-v2", self.second.version_id, "问题二", "回答二")

        self.assertTrue(self.window._open_saved_version(self.first.version_id))
        self.assertEqual(self.window.current_conversation_id, "chat-v1")

        self.assertTrue(self.window._open_saved_version(self.second.version_id))
        self.assertEqual(self.window.current_conversation_id, "chat-v2")
        texts = self._feed_texts()
        self.assertIn("问题二", texts)
        self.assertNotIn("问题一", texts)
        self.assertNotIn("回答一", texts)

    def test_version_without_history_shows_empty_state(self) -> None:
        self._answer("chat-v1", self.first.version_id, "问题一", "回答一")

        self.assertTrue(self.window._open_saved_version(self.second.version_id))

        self.assertIsNone(self.window.current_conversation_id)
        self.assertNotIn("问题一", self._feed_texts())
        self.assertEqual(self._menu_labels(), ["当前版本还没有历史问答"])

    def test_history_menu_lists_conversations_of_current_version(self) -> None:
        self._answer("chat-v1", self.first.version_id, "问题一", "回答一")
        self._answer("chat-v1", self.first.version_id, "追问一", "追问回答")
        self._answer("chat-v2", self.second.version_id, "问题二", "回答二")

        self.assertTrue(self.window._open_saved_version(self.first.version_id))
        labels = self._menu_labels()

        self.assertNotIn("当前版本还没有历史问答", labels)
        self.assertTrue(any("问题一" in label for label in labels), labels)
        self.assertTrue(all("问题二" not in label for label in labels), labels)
        # 默认恢复的是最近使用的会话，菜单里用 ● 标出。
        self.assertTrue(any(label.startswith("● ") and "问题一" in label for label in labels), labels)

    def test_clear_chat_deletes_current_conversation_and_keeps_others(self) -> None:
        self._answer("chat-v1", self.first.version_id, "问题一", "回答一")
        self._answer("chat-v2", self.first.version_id, "问题二", "回答二")
        self.assertTrue(self.window._open_saved_version(self.first.version_id))
        self.assertEqual(self.window.current_conversation_id, "chat-v2")

        with patch("main.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes) as confirm:
            self.window.clear_chat()

        prompt = confirm.call_args.args[2]
        for text in ("当前会话", "其他会话", "无法恢复"):
            self.assertIn(text, prompt)
        self.assertIsNone(self.window.current_conversation_id)
        # 只删除当前会话；其他会话的消息、证据和评估记录保留。
        self.assertEqual(self.repository.conversation_transcript("chat-v2"), [])
        self.assertEqual(len(self.repository.conversation_transcript("chat-v1")), 2)
        labels = self._menu_labels()
        self.assertFalse(any("问题二" in label for label in labels), labels)
        self.assertTrue(any("问题一" in label for label in labels), labels)
        texts = self._feed_texts()
        self.assertNotIn("回答二", texts)
        self.assertIn("已清空", " ".join(texts))

        # 模拟重启：重新从数据库恢复该版本，已删除会话不会回来。
        self.assertTrue(self.window._open_saved_version(self.first.version_id))
        self.assertEqual(self.window.current_conversation_id, "chat-v1")
        texts = self._feed_texts()
        self.assertIn("回答一", texts)
        self.assertNotIn("回答二", texts)

    def test_clear_chat_cancel_keeps_data_and_display(self) -> None:
        self._answer("chat-v1", self.first.version_id, "问题一", "回答一")
        self.assertTrue(self.window._open_saved_version(self.first.version_id))

        with patch("main.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            self.window.clear_chat()

        self.assertEqual(self.window.current_conversation_id, "chat-v1")
        self.assertEqual(len(self.repository.conversation_transcript("chat-v1")), 2)
        self.assertIn("回答一", self._feed_texts())

    def test_clear_chat_failure_rolls_back_and_keeps_display(self) -> None:
        self._answer("chat-v1", self.first.version_id, "问题一", "回答一")
        self.assertTrue(self.window._open_saved_version(self.first.version_id))
        with self.repository.connection() as conn:
            conn.execute("CREATE TRIGGER fail_messages_delete BEFORE DELETE ON messages "
                         "BEGIN SELECT RAISE(ABORT, 'test'); END")

        with patch("main.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
             patch("main.QMessageBox.critical") as critical:
            self.window.clear_chat()

        critical.assert_called_once()
        self.assertEqual(self.window.current_conversation_id, "chat-v1")
        self.assertEqual(len(self.repository.conversation_transcript("chat-v1")), 2)
        self.assertIn("回答一", self._feed_texts())

    def test_unlinked_legacy_conversation_is_view_only(self) -> None:
        with self.repository.connection() as conn:
            conn.execute(
                "INSERT INTO conversations (conversation_id, project_id, version_id, created_at, updated_at) "
                "VALUES ('legacy', ?, NULL, ?, ?)", (self.first.project_id, _stamp(), _stamp()))
            conn.execute("INSERT INTO messages (message_id, conversation_id, role, content, created_at) "
                         "VALUES ('legacy-q', 'legacy', 'user', '旧问题', ?)", (_stamp(),))
            conn.execute("INSERT INTO messages (message_id, conversation_id, role, content, created_at) "
                         "VALUES ('legacy-a', 'legacy', 'assistant', '旧回答', ?)", (_stamp(),))

        self.assertTrue(self.window._open_saved_version(self.first.version_id))
        self.assertTrue(any("未关联版本的旧记录" in label for label in self._menu_labels()))
        self.assertNotIn("旧问题", self._feed_texts())

        self.window._on_conversation_activated("legacy", True)

        texts = self._feed_texts()
        self.assertIn("旧问题", texts)
        self.assertIn("旧回答", texts)
        # 只读查看：不会把后续提问写进这条没有版本归属的旧会话。
        self.assertIsNone(self.window.current_conversation_id)


class QuestionTimeAndCopyTests(unittest.TestCase):
    """提问时间格式与悬停复制。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_same_year_and_cross_year_formats_use_local_time(self) -> None:
        zone = datetime.now().astimezone().tzinfo
        now = datetime(2026, 11, 23, 12, 0, tzinfo=zone)

        same_year = datetime(2026, 3, 5, 9, 7, tzinfo=zone).isoformat()
        self.assertEqual(format_question_time(same_year, now), "03月05日 09:07")
        previous_year = datetime(2025, 12, 31, 23, 30, tzinfo=zone).isoformat()
        self.assertEqual(format_question_time(previous_year, now), "2025年12月31日 23:30")

        # 数据库保存的是 UTC；展示前先转成本地时间再判断年份。
        utc = datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)
        expected = utc.astimezone().strftime("%m月%d日 %H:%M")
        self.assertEqual(format_question_time(utc.isoformat(), now), expected)
        self.assertEqual(format_question_time(""), "")
        self.assertEqual(format_question_time("not-a-time"), "")

    def test_hover_shows_time_and_copy_button_copies_original_text(self) -> None:
        panel = ChatPanel()
        panel.resize(720, 480)
        panel.show()
        question = "这个函数在哪里被调用？\n第二行保持原样"
        created = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc).isoformat()
        panel.add_user(question, created)
        for _ in range(3):
            QApplication.processEvents()
        bubble = panel.findChildren(UserBubble)[0]

        self.assertTrue(bubble.meta.isHidden())
        QApplication.sendEvent(bubble, QEvent(QEvent.Type.Enter))
        self.assertFalse(bubble.meta.isHidden())
        self.assertEqual(bubble.time_label.text(), format_question_time(created))

        bubble.copy_button.click()
        self.assertEqual(QApplication.clipboard().text(), question)
        self.assertEqual(bubble.copy_button.text(), "已复制")

        with patch.object(UserBubble, "_cursor_inside", return_value=False):
            bubble.leaveEvent(QEvent(QEvent.Type.Leave))
            QTest.qWait(240)
        self.assertTrue(bubble.meta.isHidden())
        panel.close()

    def test_history_replay_shows_saved_time(self) -> None:
        panel = ChatPanel()
        panel.replay([{"role": "user", "content": "旧问题",
                       "created_at": "2025-06-01T08:05:00+00:00"}])
        bubble = panel.findChildren(UserBubble)[0]
        self.assertEqual(bubble.time_label.text(),
                         format_question_time("2025-06-01T08:05:00+00:00"))
        panel.close()


if __name__ == "__main__":
    unittest.main()
