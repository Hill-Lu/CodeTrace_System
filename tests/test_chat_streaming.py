from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings, QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QPushButton, QVBoxLayout

from app.qa.chat_service import ChatService, IncompleteAnswerError
from app.storage.database import Repository
from app.projects.project_service import ProjectService
from main import CodeLensWindow
from ui.chat_panel import AssistantBubble, EvidenceCard, ProgressBubble, SystemNote, UserBubble
from ui.settings_dialog import SettingsDialog


def chunk(text=None, reason=None):
    return NS(choices=[NS(index=0, delta=NS(content=text), finish_reason=reason)])


class FakeStream:
    def __init__(self, items):
        self.items = items
        self.closed = False

    def __iter__(self):
        for item in self.items:
            if isinstance(item, Exception):
                raise item
            yield item

    def close(self):
        self.closed = True


def make_service(items, retries=0):
    client = Mock()
    stream = FakeStream(items)
    client.chat.completions.create.return_value = stream
    class AsyncStream:
        async def __aiter__(self):
            for item in stream:
                yield item
        async def close(self):
            stream.close()
    async_client = Mock()
    async_client.chat.completions.create = AsyncMock(return_value=AsyncStream())
    async_client.close = AsyncMock()
    return ChatService(client_factory=lambda **kwargs: client, retries=retries,
                       async_client_factory=lambda **kwargs: async_client), client, stream


ARGS = ("问题", "代码证据", "test-key", "https://example.invalid/v1", "test-model")


class ChatStreamServiceTests(unittest.TestCase):
    def test_async_stream_requires_normal_finish_and_ignores_empty_chunks(self):
        async def collect(service):
            return [text async for text in service.astream_answer(*ARGS)]
        service, _, _ = make_service([NS(choices=[]), chunk(), chunk("完整"), chunk(None, "stop")])
        self.assertEqual(asyncio.run(collect(service)), ["完整"])
        for ending in (None, "length", "content_filter"):
            with self.subTest(ending=ending):
                service, _, _ = make_service([chunk("半截", ending)])
                with self.assertRaises(IncompleteAnswerError):
                    asyncio.run(collect(service))

    def test_empty_chunks_and_stop_preserve_whitespace(self):
        service, client, stream = make_service([
            NS(choices=[]), chunk(), chunk(""), chunk("第一段"), chunk("\n\n"),
            chunk("第二段 [1]", "stop"),
        ])
        self.assertEqual(list(service.stream_answer(*ARGS)), ["第一段", "\n\n", "第二段 [1]"])
        self.assertTrue(client.chat.completions.create.call_args.kwargs["stream"])
        self.assertTrue(stream.closed)
        client.close.assert_called_once()

    def test_incomplete_answers_never_complete_or_retry(self):
        cases = [([chunk("部分回答")], "正常完成标记"),
                 ([chunk("部分回答"), OSError("secret test-key")], "连接中断"),
                 ([chunk("部分回答", "length")], "截断"),
                 ([chunk("部分回答", "content_filter")], "过滤"),
                 ([chunk(None, "tool_calls")], "工具调用"),
                 ([chunk(" \n", "stop")], "有效回答")]
        for items, message in cases:
            with self.subTest(message=message):
                service, client, stream = make_service(items, retries=1)
                with self.assertRaisesRegex(IncompleteAnswerError, message) as raised:
                    list(service.stream_answer(*ARGS))
                self.assertNotIn("test-key", str(raised.exception))
                self.assertEqual(client.chat.completions.create.call_count, 1)
                self.assertTrue(stream.closed)

    @patch("app.qa.chat_service.time.sleep")
    def test_retry_only_before_first_text(self, sleep):
        service, client, stream = make_service([chunk("完整回答", "stop")], retries=1)
        client.chat.completions.create.side_effect = [OSError("connection failed"), stream]
        self.assertEqual("".join(service.stream_answer(*ARGS)), "完整回答")
        self.assertEqual(client.chat.completions.create.call_count, 2)

    @patch("app.qa.chat_service.time.sleep")
    def test_request_failure_is_reported_and_client_closed(self, sleep):
        service, client, _stream = make_service([], retries=1)
        client.chat.completions.create.side_effect = OSError("secret test-key")
        with self.assertRaisesRegex(RuntimeError, "流式请求失败：OSError"):
            list(service.stream_answer(*ARGS))
        self.assertEqual(client.chat.completions.create.call_count, 2)
        client.close.assert_called_once()

    def test_real_sdk_done_is_not_a_substitute_for_finish_reason(self):
        try:
            import httpx2 as httpx
        except ImportError:
            import httpx
        from openai import OpenAI

        for finish in (None, "stop"):
            with self.subTest(finish=finish):
                data = {"id": "test", "object": "chat.completion.chunk", "created": 1,
                        "model": "test-model", "choices": [{"index": 0,
                        "delta": {"content": "答案"}, "finish_reason": finish}]}
                wire = f"data: {json.dumps(data)}\n\ndata: [DONE]\n\n"
                def respond(request):
                    self.assertTrue(json.loads(request.content)["stream"])
                    return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=wire)
                client = OpenAI(api_key="test-key", http_client=httpx.Client(transport=httpx.MockTransport(respond)))
                service = ChatService(client_factory=lambda **kwargs: client, retries=0)
                if finish:
                    self.assertEqual(list(service.stream_answer(*ARGS)), ["答案"])
                else:
                    with self.assertRaises(IncompleteAnswerError):
                        list(service.stream_answer(*ARGS))


class ChatStreamIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.repository = Repository(root / "test.sqlite3")
        project = root / "demo"
        project.mkdir()
        (project / "sample.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
        version = ProjectService(self.repository, root / "storage").import_directory(project)
        row = self.repository.list_chunks(version.version_id)[0]
        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        settings.setValue("embedding/wizard_seen", "true")
        settings.setValue("guide/seen", True)
        with patch("main.QSettings", return_value=settings), patch("main.Repository", return_value=self.repository):
            self.window = CodeLensWindow()
        self.window.current_project_id = version.project_id
        self.window.current_version_id = version.version_id
        self.window._has_embedding_config = lambda: True
        self.window._has_chat_config = lambda: True
        self.window._embedding_config = lambda: dict(dimensions="2", top_k="1", api_key="test-key", base_url=ARGS[3], model="embedding")
        self.window._chat_config = lambda: dict(api_key="test-key", base_url=ARGS[3], model="chat")
        self.window.embedding_service = Mock()
        self.window.embedding_service.aembed_query = AsyncMock(return_value=[1.0, 0.0])
        self.window.vector_service = Mock()
        self.window.vector_service.search.return_value = [NS(chunk_id=row["chunk_id"], score=0.9)]
        self.release = threading.Event()

    def tearDown(self):
        self.release.set()
        self.wait_until(lambda: not self.window._answer_busy)
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def wait_until(self, predicate):
        if predicate():
            return
        loop = QEventLoop()
        poll = QTimer()
        poll.timeout.connect(lambda: loop.quit() if predicate() else None)
        poll.start(10)
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        timeout.start(5000)
        loop.exec()
        poll.stop()
        timeout.stop()
        self.assertTrue(predicate(), "等待流式 UI 状态超时")

    def counts(self):
        with self.repository.connection() as conn:
            return tuple(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                         for table in ("messages", "evidences", "evidence_scores"))

    def test_message_bubbles_follow_chat_viewport_width(self):
        self.assertTrue(self.window.chat_panel.testAttribute(Qt.WidgetAttribute.WA_StyledBackground))
        self.window.chat_panel.add_user("用户问题")
        self.window.chat_panel.add_user("这是一段用于验证长消息会按照聊天窗口宽度自动换行的文字" * 20)
        self.window.chat_panel.add_assistant("系统回答")
        self.window.chat_panel.scroll.viewport().resize(900, 600)
        self.app.processEvents()
        self.window.chat_panel._apply_widths()
        users = self.window.chat_panel.findChildren(UserBubble)
        short_wide, long_wide = users[0].bubble.width(), users[1].bubble.width()
        assistant = self.window.chat_panel.findChildren(AssistantBubble)[0]
        reply_icon = assistant.parentWidget().findChild(QLabel, "systemReplyIcon")
        self.assertIsNotNone(reply_icon)
        self.assertEqual(reply_icon.property("themeIcon"), "robot")
        self.assertFalse(reply_icon.pixmap().isNull())
        self.assertIsNone(assistant.findChild(QLabel, "systemReplyIcon"))
        self.assertIsInstance(assistant.parentWidget().layout(), QVBoxLayout)
        self.assertEqual(assistant.parentWidget().layout().indexOf(assistant), 1)
        icon_row = assistant.parentWidget().layout().itemAt(0).layout()
        self.assertEqual(icon_row.itemAt(0).spacerItem().sizeHint().width(), 8)
        self.assertLess(short_wide, long_wide)
        self.assertEqual(long_wide, int(self.window.chat_panel.scroll.viewport().width() * 0.75))
        self.assertGreater(assistant.width(), long_wide)
        self.window.chat_panel.scroll.viewport().resize(500, 600)
        self.app.processEvents()
        self.window.chat_panel._apply_widths()
        self.assertEqual(users[0].bubble.width(), short_wide)
        self.assertLess(users[1].bubble.width(), long_wide)
        self.assertEqual(users[1].bubble.width(), int(self.window.chat_panel.scroll.viewport().width() * 0.75))

    def test_submit_without_project_shows_import_prompt(self):
        self.window.current_project_id = None
        self.window.current_version_id = None
        self.window.chat_panel.input.setPlainText("这个项目做什么？")
        with patch("main.NoticeDialog") as notice:
            self.window.chat_panel.ask_button.click()
        notice.assert_not_called()
        self.assertIn("请先导入项目文件", " ".join(label.text() for label in self.window.chat_panel.findChildren(QLabel)))
        self.assertEqual(self.window.chat_panel.question_text(), "")
        self.assertTrue(self.window.tasks.available)

    def test_progress_bubble_stays_compact_and_left_aligned(self):
        self.window.chat_panel.scroll.viewport().resize(1000, 600)
        self.window.chat_panel.set_busy(True, "正在检索代码并生成回答…")
        self.app.processEvents()
        self.window.chat_panel._apply_widths()
        progress = self.window.chat_panel.findChildren(ProgressBubble)[0]
        reply_icon = progress.parentWidget().findChild(QLabel, "systemReplyIcon")
        self.assertIsNotNone(reply_icon)
        self.assertEqual(reply_icon.property("themeIcon"), "robot")
        self.assertFalse(reply_icon.pixmap().isNull())
        self.assertEqual(progress.parentWidget().layout().indexOf(progress), 1)
        self.assertLessEqual(progress.width(), 300)
        self.assertLess(progress.width(), int(self.window.chat_panel.scroll.viewport().width() * 0.6))
        self.assertEqual(progress.spinner.objectName(), "busySpinner")
        self.assertTrue(progress.spinner._timer.isActive())
        self.assertEqual(progress.findChildren(QProgressBar), [])
        self.assertLess(progress.layout().indexOf(progress.spinner), progress.layout().indexOf(progress.label))
        self.assertTrue(progress.layout().itemAt(0).alignment() & Qt.AlignmentFlag.AlignTop)
        row = progress.parentWidget()
        self.assertLess(progress.geometry().left(), row.width() // 4)

    def test_verification_stage_updates_stream_label_to_evidence(self):
        self.window.chat_panel.append_stream("回答正文")
        self.app.processEvents()
        self.window.chat_panel.update_stage("⑥ 核验覆盖度")
        self.assertEqual(self.window.chat_panel._stream_label.text(), "正在生成证据…")

    def test_system_error_note_expands_and_remains_left_aligned(self):
        self.window.chat_panel.scroll.viewport().resize(800, 600)
        self.window.chat_panel.add_note(
            "问答失败，未保存：Embedding 接口调用失败：APIConnectionError",
            tone="error",
        )
        self.app.processEvents()
        self.window.chat_panel._apply_widths()
        note = self.window.chat_panel.findChildren(SystemNote)[-1]
        self.assertEqual(note.width(), int(self.window.chat_panel.scroll.viewport().width() * 0.75))
        self.assertTrue(note.alignment() & Qt.AlignmentFlag.AlignLeft)

    def start_stream(self, failure=False):
        def items():
            yield chunk("第一段")
            if not self.release.wait(5):
                raise TimeoutError("test timeout")
            if failure:
                raise OSError("network interrupted")
            yield chunk("\n\n第二段 [1]")
            yield chunk(None, "stop")
        self.window.chat_service, _, _ = make_service(items())
        self.window.chat_panel.input.setPlainText("这个函数做什么？")
        self.window.ask_question()
        self.wait_until(lambda: bool(self.window.chat_panel.findChildren(AssistantBubble)) and
                        self.window.chat_panel.findChildren(AssistantBubble)[0].body.toPlainText() == "第一段")

    def test_live_text_then_atomic_save_without_duplicate_bubble(self):
        self.start_stream()
        self.assertIn("生成", self.window.statusBar().currentMessage())
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertFalse(self.window.chat_panel.clear_button.isEnabled())
        # 生成期间再次提交（键盘或程序调用）不能启动第二个线程，只保留当前回答。
        self.window.ask_question()
        self.release.set()
        self.wait_until(lambda: not self.window._answer_busy)
        self.assertEqual(self.counts(), (2, 1, 1))
        with self.repository.connection() as conn:
            answer = conn.execute("SELECT content FROM messages WHERE role='assistant'").fetchone()[0]
        self.assertEqual(answer, "第一段\n\n第二段 [1]")
        transcript = self.repository.conversation_transcript(self.window.current_conversation_id)
        user_message = self.window.chat_panel.findChild(UserBubble)
        self.assertEqual(user_message.message_id, transcript[0]["message_id"])
        self.assertEqual(len(self.window.chat_panel.findChildren(AssistantBubble)), 1)
        self.assertEqual(len(self.window.chat_panel.findChildren(EvidenceCard)), 1)
        panel = self.window.chat_panel
        from ui.answer_statistics import AnswerStatisticsCard
        live = panel.findChild(AnswerStatisticsCard)
        self.assertIsNotNone(live)
        live_labels = [label.text() for label in live.findChildren(QLabel)]
        self.assertIn("模型用量", live_labels)
        live_badge = panel.findChild(QLabel, "confidenceBadge").text()
        from ui.chat_panel import ChatPanel
        historical = ChatPanel()
        historical.replay(transcript)
        saved = historical.findChild(AnswerStatisticsCard)
        self.assertEqual([label.text() for label in saved.findChildren(QLabel)], live_labels)
        self.assertEqual(historical.findChild(QLabel, "confidenceBadge").text(), live_badge)
        historical.close()
        self.assertIn("问答完成", self.window.statusBar().currentMessage())
        self.assertTrue(self.window.chat_panel.ask_button.isEnabled())

    def test_removed_buttons_are_gone_and_only_the_primary_action_remains(self):
        panel = self.window.chat_panel
        texts = {button.text() for button in panel.findChildren(QPushButton)}
        for removed in ("语义检索", "继续补充解答与证据", "更多操作"):
            self.assertNotIn(removed, texts)
        self.assertFalse(hasattr(panel, "search_button"))
        self.assertFalse(hasattr(panel, "stop_button"))
        self.assertEqual(panel.ask_button.text(), "回答并引用")
        self.assertEqual(panel.ask_button.property("role"), "ask")

    def test_chunk_table_keeps_readable_headers_and_path_tooltips(self):
        table = self.window.chunk_table
        self.assertGreaterEqual(table.horizontalHeader().minimumSectionSize(), 80)
        record = {"relative_path": "src/very/long/path/to/demo.py", "language": "python",
                  "node_type": "function", "symbol_name": "very_long_symbol_name_to_read",
                  "start_line": 10, "end_line": 20, "parse_mode": "结构化分块",
                  "absolute_path": "C:/demo.py", "score": 0.5, "confidence": None}
        table.setRowCount(1)
        self.window._set_chunk_row(0, record)
        self.assertEqual(table.item(0, 0).toolTip(), record["relative_path"])
        self.assertEqual(table.item(0, 3).toolTip(), record["symbol_name"])

    def test_answer_button_switches_in_place_and_restores_after_stop(self):
        self.start_stream()
        panel = self.window.chat_panel
        # 同一个按钮对象原位切换，不新增第二个“停止回答”按钮。
        self.assertEqual(panel.ask_button.text(), "停止回答")
        self.assertEqual(panel.ask_button.property("role"), "stop")
        self.assertTrue(panel.ask_button.isEnabled())
        stop_buttons = [button for button in panel.findChildren(QPushButton)
                        if button.text() == "停止回答"]
        self.assertEqual(stop_buttons, [panel.ask_button])

        panel.ask_button.click()
        self.assertEqual(panel.ask_button.text(), "正在停止…")
        self.assertFalse(panel.ask_button.isEnabled())
        self.assertIn("正在停止", self.window.statusBar().currentMessage())

        self.release.set()
        self.wait_until(lambda: not self.window.tasks.busy)
        self.assertEqual(panel.ask_button.text(), "回答并引用")
        self.assertTrue(panel.ask_button.isEnabled())
        self.assertEqual(panel.ask_button.property("role"), "ask")
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_clear_during_answer_stops_first_and_saves_nothing(self):
        self.start_stream()
        # 清空按钮在生成中禁用；直接调用也只会先安全停止，不会删除或写入半截回答。
        self.window.clear_chat()
        self.assertEqual(self.window.tasks.state, "stopping")
        self.assertIn("正在停止回答", self.window.statusBar().currentMessage())
        self.assertEqual(self.window.chat_panel.ask_button.text(), "正在停止…")
        self.release.set()
        self.wait_until(lambda: not self.window.tasks.busy)
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.window.chat_panel.ask_button.text(), "回答并引用")

    def test_reliability_card_has_no_follow_up_or_more_actions(self):
        panel = self.window.chat_panel
        result = {"score": .75, "level": "中", "evidence_support": .9, "coverage_score": .5,
                  "grounded_claim_ratio": 1, "citation_accuracy": 1, "contradiction_penalty": 0,
                  "contradictions": [], "aspects": [
                      {"text": "文件位置", "status": "covered", "supporting_evidence": [1]},
                      {"text": "异常处理", "status": "partial", "supporting_evidence": [1],
                       "missing_reason": "缺少服务层"}]}
        panel.add_assistant("回答")
        panel.add_reliability(result, {"final_evidence": 1}, "full", [])
        texts = {button.text() for button in panel.findChildren(QPushButton)}
        self.assertNotIn("继续补充解答与证据", texts)
        self.assertNotIn("更多操作", texts)

    def test_daily_chat_without_evidence_is_saved_and_shows_low_relevance(self):
        from app.qa.evidence_service import fallback_query_plan
        self.window.chat_service, _, _ = make_service([chunk("你好！有什么可以帮你？", "stop")])
        self.window.chat_panel.input.setPlainText("你好")
        with patch("app.workflows.EvidenceAssessmentService.plan", AsyncMock(return_value=fallback_query_plan("你好"))), \
             patch("app.workflows.RetrievalService.retrieve", AsyncMock(return_value={
                 "rows": [], "scores": {}, "stats": {"total_chunks": 1}})):
            self.window.ask_question()
            self.wait_until(lambda: not self.window._answer_busy)
        self.assertEqual(self.counts(), (2, 0, 1))
        bubbles = self.window.chat_panel.findChildren(AssistantBubble)
        self.assertEqual(len(bubbles), 1)
        self.assertEqual(bubbles[0].body.toPlainText(), "你好！有什么可以帮你？")
        labels = " ".join(label.text() for label in bubbles[0].findChildren(QLabel))
        self.assertIn("代码证据相关性：低", labels)
        self.assertNotIn("待核验", labels)
        self.assertNotIn("0.0000", labels)
        self.assertNotIn("问答失败", labels)
        self.assertEqual(len(self.window.chat_panel.findChildren(EvidenceCard)), 0)
        self.assertIn("对话已完成并保存", self.window.statusBar().currentMessage())

    def test_disconnect_keeps_partial_visible_but_saves_nothing(self):
        self.start_stream(failure=True)
        self.release.set()
        self.wait_until(lambda: not self.window._answer_busy)
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.window.chat_panel.findChildren(AssistantBubble)[0].body.toPlainText(), "第一段")
        self.assertTrue(any("未保存" in label.text() for label in self.window.chat_panel.findChildren(QLabel)))
        self.assertEqual(len(self.window.chat_panel.findChildren(EvidenceCard)), 0)
        self.assertTrue(self.window.chat_panel.ask_button.isEnabled())
        self.assertEqual(self.window.chat_panel.ask_button.text(), "回答并引用")
        self.assertIsNone(self.window.chat_panel._stream_bubble)
        # 同一窗口失败后再次提问，不能把前一次的片段拼进新回答。
        self.window.chat_service, _, _ = make_service([chunk("重试后的完整回答 [1]", "stop")])
        self.window.chat_panel.input.setPlainText("重新提问")
        self.window.ask_question()
        self.wait_until(lambda: not self.window._answer_busy)
        self.assertEqual(self.counts(), (2, 1, 1))
        with self.repository.connection() as conn:
            answer = conn.execute("SELECT content FROM messages WHERE role='assistant'").fetchone()[0]
        self.assertEqual(answer, "重试后的完整回答 [1]")
        self.assertEqual(len(self.window.chat_panel.findChildren(AssistantBubble)), 2)

    def test_database_failure_rolls_back_complete_answer_and_evidence(self):
        with self.repository.connection() as conn:
            conn.execute("CREATE TRIGGER fail_score BEFORE INSERT ON evidence_scores BEGIN SELECT RAISE(ABORT, 'test'); END")
        self.start_stream()
        self.release.set()
        self.wait_until(lambda: not self.window._answer_busy)
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertIn("保存失败", self.window.statusBar().currentMessage())
        self.assertEqual(len(self.window.chat_panel.findChildren(EvidenceCard)), 0)

    def test_stop_during_request_output_and_retry_closes_resources_without_save(self):
        for phase in ("request", "output", "retry"):
            with self.subTest(phase=phase):
                entered = threading.Event()
                closed_threads = []
                class Stream:
                    async def __aiter__(self):
                        yield chunk("保留的片段")
                        entered.set()
                        await asyncio.sleep(60)
                    async def close(self):
                        closed_threads.append(threading.get_ident())
                async def create(**kwargs):
                    if phase == "output":
                        return Stream()
                    entered.set()
                    if phase == "retry":
                        raise OSError("temporary disconnect")
                    await asyncio.sleep(60)
                async def close():
                    closed_threads.append(threading.get_ident())
                client = Mock()
                client.chat.completions.create = AsyncMock(side_effect=create)
                client.close = AsyncMock(side_effect=close)
                self.window.chat_service = ChatService(retries=3, async_client_factory=lambda **_: client)
                self.window.chat_panel.input.setPlainText("取消测试")
                self.window.ask_question()
                self.wait_until(entered.is_set)
                if phase == "output":
                    self.wait_until(lambda: self.window.chat_panel._stream_bubble is not None)
                # 问答只有一个主按钮：生成期间原位显示“停止回答”。
                self.assertEqual(self.window.chat_panel.ask_button.text(), "停止回答")
                self.window.chat_panel.ask_button.click()
                self.assertEqual(self.window.chat_panel.ask_button.text(), "正在停止…")
                self.assertFalse(self.window.chat_panel.ask_button.isEnabled())
                self.assertFalse(self.window.tasks.available)
                self.window.ask_question()
                self.wait_until(lambda: not self.window.tasks.busy)
                self.assertEqual(self.counts(), (0, 0, 0))
                self.assertEqual(client.chat.completions.create.await_count, 1)
                client.close.assert_awaited_once()
                self.assertTrue(all(t != threading.get_ident() for t in closed_threads))
                self.assertEqual(len(closed_threads), 2 if phase == "output" else 1)
                self.assertTrue(any("未保存" in label.text() for label in self.window.chat_panel.findChildren(QLabel)))
                stopped = [label for label in self.window.chat_panel.findChildren(QLabel) if "已停止" in label.text()]
                self.assertTrue(stopped)
                self.assertTrue(all(label.objectName() == "chatSystemNote" for label in stopped))
                if phase == "output":
                    self.assertTrue(any(b.body.toPlainText() == "保留的片段" for b in self.window.chat_panel.findChildren(AssistantBubble)))
                self.assertTrue(self.window.tasks.available)
        self.window.chat_service, _, _ = make_service([chunk("新的完整回答", "stop")])
        self.window.chat_panel.input.setPlainText("重新提问")
        self.window.ask_question()
        self.wait_until(lambda: not self.window.tasks.busy)
        self.assertEqual(self.counts(), (2, 1, 1))

    def test_window_close_waits_for_worker_and_preserves_no_partial_answer(self):
        entered, cleaned = threading.Event(), threading.Event()
        # 本测试只验证检索期间退出；规划请求必须离线，不能等待真实网络失败。
        self.window.chat_service.json_completion = AsyncMock(side_effect=RuntimeError("offline planning"))
        async def delayed_query(*args):
            entered.set()
            try:
                await asyncio.sleep(60)
            finally:
                await asyncio.sleep(.04)
                cleaned.set()
        self.window.embedding_service.aembed_query = AsyncMock(side_effect=delayed_query)
        self.window.show()
        self.window.chat_panel.input.setPlainText("等待检索时退出")
        self.window.ask_question()
        self.wait_until(entered.is_set)
        self.window.close()
        self.assertEqual(self.window.tasks.state, "exiting")
        self.assertTrue(self.window.isVisible())
        self.wait_until(lambda: not self.window.tasks.busy)
        self.assertTrue(cleaned.is_set())
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_all_entrypoints_remain_guarded_until_task_thread_exits(self):
        entered = threading.Event()
        async def operation(token, emit):
            entered.set()
            await asyncio.sleep(60)
        self.window.tasks.start("search", operation)
        self.wait_until(entered.is_set)
        task_id = self.window.tasks.task_id
        with patch("main.QFileDialog.getExistingDirectory") as directory, patch("main.QFileDialog.getOpenFileName") as archive, patch("main.SettingsDialog") as settings:
            self.window.open_project()
            self.window.import_zip()
            self.window.rescan_current_version()
            self.window.start_embedding()
            self.window.run_semantic_search()
            self.window.ask_question()
            self.window.open_settings()
            self.window.clear_chat()
            directory.assert_not_called()
            archive.assert_not_called()
            settings.assert_not_called()
        self.assertEqual(self.window.tasks.task_id, task_id)
        self.assertFalse(self.window.version_selector.isEnabled())
        self.assertTrue(self.window._guide_state()["busy"])
        self.window.cancel_current_task()
        self.wait_until(lambda: not self.window.tasks.busy)

    def test_main_close_during_shared_connection_test(self):
        entered, cleaned = threading.Event(), threading.Event()
        async def connection(*args):
            entered.set()
            try:
                await asyncio.sleep(60)
            finally:
                cleaned.set()
        self.window.model_settings.save({"chat/url": "https://example.invalid/v1", "chat/model": "test", "chat/key": "fake"})
        dialog = SettingsDialog(self.window.model_settings, self.window)
        self.window.show()
        dialog.show()
        with patch("ui.settings_dialog.test_connection", connection):
            dialog.run_connection_test("chat")
            self.wait_until(entered.is_set)
            self.assertIs(dialog.tasks, self.window.tasks)
            self.window.close()
            self.wait_until(lambda: not self.window.tasks.busy)
        self.assertTrue(cleaned.is_set())
        self.assertFalse(self.window.isVisible())
        self.assertFalse(dialog.isVisible())


if __name__ == "__main__":
    unittest.main()
