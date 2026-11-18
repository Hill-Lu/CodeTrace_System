import asyncio
import os
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, QTimer, QSettings
from PySide6.QtWidgets import QApplication

from app.runtime.task_control import TaskController, TaskCancelled, CancellationToken
from app.storage.database import Repository
from app.projects.project_service import ProjectService
from app.retrieval.vector_service import VectorService
from app.models import EmbeddingResult
from ui.settings_dialog import SettingsDialog


def wait_for(predicate):
    if predicate():
        return
    loop = QEventLoop()
    poll, timeout = QTimer(), QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    poll.start(5)
    timeout.start(5000)
    loop.exec()
    poll.stop()
    timeout.stop()
    if not predicate():
        raise AssertionError("等待线程结束超时")


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_every_kind_excludes_others_and_shutdown_waits_for_cleanup(self):
        for kind in ("import", "embedding", "search", "answer", "connection"):
            with self.subTest(kind=kind):
                controller = TaskController()
                entered, cleaned = threading.Event(), threading.Event()
                cleanup_threads, outcomes, ready = [], [], []
                async def operation(token, emit):
                    entered.set()
                    try:
                        await asyncio.sleep(60)
                    finally:
                        await asyncio.sleep(.04)
                        cleanup_threads.append(threading.get_ident())
                        cleaned.set()
                controller.result.connect(lambda *args: outcomes.append(args))
                controller.shutdown_ready.connect(lambda: ready.append(cleaned.is_set()))
                self.assertTrue(controller.start(kind, operation))
                wait_for(entered.is_set)
                for other in ("import", "embedding", "search", "answer", "connection"):
                    self.assertFalse(controller.start(other, operation))
                controller.shutdown()
                self.assertEqual(controller.state, "exiting")
                self.assertTrue(controller.busy)
                wait_for(lambda: not controller.busy)
                self.assertEqual(ready, [True])
                self.assertEqual(len(outcomes), 1)
                self.assertEqual(outcomes[0][1], "cancelled")
                self.assertNotEqual(cleanup_threads[0], threading.get_ident())
                self.assertFalse(controller.start(kind, operation))

    def test_cancel_wins_over_queued_success_and_drops_stale_events(self):
        controller = TaskController()
        results, events = [], []
        controller.result.connect(lambda *args: results.append(args))
        controller.event.connect(lambda *args: events.append(args))
        self.assertTrue(controller.start("answer", lambda token, emit: "complete"))
        old_id = controller.task_id
        # GUI 尚未处理结果时取消，即使 worker 已产生成功信号也不能提交。
        controller.cancel()
        controller._event(old_id, "text", "late")
        wait_for(lambda: not controller.busy)
        self.assertEqual(results[0][1], "cancelled")
        self.assertEqual(events, [])
        self.assertTrue(controller.start("search", lambda token, emit: "new"))
        controller._outcome(old_id, "success", "stale")
        controller._event(old_id, "text", "stale")
        wait_for(lambda: not controller.busy)
        self.assertEqual([r[1] for r in results], ["cancelled", "success"])

    def test_result_callback_cannot_start_next_task_before_thread_settles(self):
        controller = TaskController()
        attempts = []
        controller.result.connect(lambda *_: attempts.append(controller.start("search", lambda t, e: None)))
        controller.start("answer", lambda t, e: "done")
        wait_for(lambda: not controller.busy)
        self.assertEqual(attempts, [False])
        self.assertTrue(controller.available)

    def test_settings_close_cancels_and_waits(self):
        with tempfile.TemporaryDirectory() as root:
            from pathlib import Path
            from app.storage.database import Repository
            from app.storage.model_settings import ModelSettings
            settings = ModelSettings(Repository(Path(root) / "settings.sqlite3"))
            settings.save({"chat/url": "https://example.invalid/v1", "chat/model": "test", "chat/key": "fake"})
            dialog = SettingsDialog(settings)
            entered, cleaned = threading.Event(), threading.Event()
            async def delayed(*args):
                entered.set()
                try:
                    await asyncio.sleep(60)
                finally:
                    await asyncio.sleep(.03)
                    cleaned.set()
            with patch("ui.settings_dialog.test_connection", delayed):
                dialog.show()
                dialog.run_connection_test("chat")
                wait_for(entered.is_set)
                dialog.close()
                self.assertTrue(dialog.isVisible())
                self.assertTrue(dialog._busy)
                wait_for(lambda: not dialog.tasks.busy)
                self.assertTrue(cleaned.is_set())
                self.assertFalse(dialog.isVisible())
            dialog.deleteLater()


class CancelledStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repository = Repository(self.root / "db.sqlite")
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "a.py").write_text("def one():\n    return 1\n")
        self.service = ProjectService(self.repository, self.root / "storage")
        self.version = self.service.import_directory(self.project)

    def tearDown(self):
        self.temp.cleanup()

    def test_import_cancel_removes_only_unfinished_version(self):
        (self.project / "a.py").write_text("def two():\n    return 2\n")
        def progress(stage, *_):
            if stage == "保存代码块":
                raise TaskCancelled()
        self.service.progress = progress
        with self.assertRaises(TaskCancelled):
            self.service.import_directory(self.project)
        with self.repository.connection() as conn:
            rows = conn.execute("SELECT version_id,status FROM project_versions").fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows], [(self.version.version_id, "ready")])
        self.assertTrue(self.repository.list_chunks(self.version.version_id))

    def test_cancel_staged_index_and_failed_publish_preserve_previous_index(self):
        vectors = VectorService(self.root / "storage", self.repository)
        row = self.repository.list_chunks(self.version.version_id)[0]
        embeddings = [EmbeddingResult(row["chunk_id"], "hash", [1., 0.], "old", 2)]
        old = vectors.build_index(self.version.version_id, embeddings, "old", 2)
        original = Path(old.index_path).read_bytes()
        class CancelAfterWrite(CancellationToken):
            calls = 0
            def check(self):
                self.calls += 1
                if self.calls == 2:
                    self.cancel()
                super().check()
        with self.assertRaises(TaskCancelled):
            vectors.build_index(self.version.version_id, embeddings, "new", 2, CancelAfterWrite())
        self.assertEqual(Path(old.index_path).read_bytes(), original)
        self.assertIsNone(self.repository.find_ready_vector_index(self.version.version_id, "new", 2))
        with patch.object(self.repository, "publish_vector_index", side_effect=RuntimeError("database unavailable")):
            with self.assertRaises(RuntimeError):
                vectors.build_index(self.version.version_id, embeddings, "new", 2)
        self.assertEqual(Path(old.index_path).read_bytes(), original)
        self.assertTrue(self.repository.find_ready_vector_index(self.version.version_id, "old", 2))
        self.assertFalse(list(Path(old.index_path).parent.glob("*.tmp.*")))
        self.assertFalse(list(Path(old.index_path).parent.glob("*.backup")))
