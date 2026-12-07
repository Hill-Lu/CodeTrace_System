"""更新体验优化（任务 A）的行为测试。

覆盖：每次启动自动检查、手动检查的即时状态与防重复、状态栏结果反馈、
更新辅助程序的阶段上报，以及阶段窗口的显示与错误保留。
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from app.storage.database import Repository
from app.runtime.task_control import TaskController
from app.updates.update_core import UpdateError, atomic_json
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from tests.test_updates import manifest
from tools import updater
from ui.update_manager import UpdateManager
from ui.update_progress_dialog import UpdateProgressWindow
from ui.update_status import UpdateStatusChip


class UpdateManagerStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.tasks = TaskController(self.window)
        self.window._closing = False
        self.window.settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                                         "CodeTraceTest", "update-experience")
        self.window.settings.clear()
        self.window.statusBar = MagicMock()
        self.manager = UpdateManager(self.window)
        self.started, self.finished = [], []
        self.manager.check_started.connect(lambda: self.started.append(True))
        self.manager.check_finished.connect(lambda state, value: self.finished.append((state, value)))

    def tearDown(self):
        self.manager.jobs.shutdown()
        self.window.close()
        self.window.settings.clear()

    def enable_updates(self):
        return (patch("ui.update_manager.UPDATE_PUBLIC_KEY", "a" * 44),
                patch("ui.update_manager.install_root", return_value=Path("C:/install")),
                patch("ui.update_manager.VERSION", "1.0.7"))

    def test_auto_check_runs_on_every_launch(self):
        """同一天第二次启动也要检查，不能被上一次的 24 小时限制挡住。"""
        self.window.settings.setValue("updates/last_check", __import__("time").time())
        key, root, version = self.enable_updates()
        with key, root, version, patch.object(self.manager.jobs, "start", return_value=True) as start:
            self.assertTrue(self.manager.check(manual=False))
        self.assertEqual(start.call_count, 1)
        self.assertEqual(self.started, [True])

    def test_development_build_is_silent_for_automatic_check(self):
        with patch("ui.update_manager.UPDATE_PUBLIC_KEY", ""), patch("ui.update_manager.QMessageBox") as box:
            self.assertFalse(self.manager.check(manual=False))
            box.information.assert_not_called()

    def test_manual_check_reports_state_and_blocks_duplicate(self):
        key, root, version = self.enable_updates()
        with key, root, version, patch.object(self.manager.jobs, "start", return_value=True) as start:
            self.assertTrue(self.manager.check(manual=True))
            # 真实任务会占用调度器；这里模拟后台任务仍在运行，重复点击必须被忽略。
            self.manager.jobs.state = "running"
            self.manager.jobs.thread = object()
            self.assertFalse(self.manager.check(manual=True))
        self.assertEqual(start.call_count, 1)
        self.assertEqual(self.started, [True])
        self.manager.jobs.state = "idle"
        self.manager.jobs.thread = None

    def test_results_are_published_to_the_status_channel(self):
        latest = {"manifest": dict(manifest({"CodeTraceApp.exe": b"app"}), version="1.0.7"),
                  "envelope": b"{}", "download_size": 3}
        with patch("ui.update_manager.VERSION", "1.0.7"):
            self.manager._result("update-check", "success", latest)
        self.assertEqual(self.finished, [("latest", "1.0.7")])

        available = {"manifest": manifest({"CodeTraceApp.exe": b"app"}),
                     "envelope": b"{}", "download_size": 3}
        with patch("ui.update_manager.VERSION", "1.0.0"), patch("ui.update_manager.QMessageBox"):
            self.manager._result("update-check", "success", available)
        self.assertEqual(self.finished[-1], ("available", "1.0.1"))

    def test_automatic_failure_is_non_blocking(self):
        self.manager.manual = False
        with patch("ui.update_manager.QMessageBox") as box:
            self.manager._result("update-check", "failed", "网络不可达")
            box.information.assert_not_called()
        self.assertEqual(self.finished, [("failed", "网络不可达")])

    def test_manual_failure_explains_the_problem(self):
        self.manager.manual = True
        with patch("ui.update_manager.QMessageBox") as box:
            self.manager._result("update-check", "failed", "网络不可达")
            self.assertIn("检查更新失败", box.information.call_args.args[2])

    def test_ready_download_publishes_waiting_state(self):
        available = {"manifest": manifest({"CodeTraceApp.exe": b"app"}),
                     "envelope": b"{}", "download_size": 3}
        self.manager._result("update-check", "success", available)
        with patch("ui.update_manager.QMessageBox") as box, \
                patch("ui.update_manager.QTimer.singleShot"):
            box.question.return_value = box.StandardButton.No
            self.manager._result("update-download", "success", "1.0.1")
        self.assertEqual(self.finished[-1], ("ready", "1.0.1"))

    def test_status_entry_reopens_offer_only_when_idle(self):
        available = {"manifest": manifest({"CodeTraceApp.exe": b"app"}),
                     "envelope": b"{}", "download_size": 3}
        with patch("ui.update_manager.VERSION", "1.0.0"), patch("ui.update_manager.QMessageBox"):
            self.manager._result("update-check", "success", available)
            with patch.object(self.manager, "_offer") as offer:
                self.assertTrue(self.manager.open_offer())
                offer.assert_called_once()
                self.manager.jobs.thread = object()
                try:
                    self.assertFalse(self.manager.open_offer())
                finally:
                    self.manager.jobs.thread = None


class UpdateStatusChipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.chip = UpdateStatusChip()
        self.clicks = []
        self.chip.clicked.connect(lambda: self.clicks.append(True))

    def tearDown(self):
        self.chip.close()
        self.chip.deleteLater()

    def click(self):
        center = QPointF(*self.chip.rect().center().toTuple())
        event = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, center, center,
                            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
        self.chip.mouseReleaseEvent(event)

    def test_checking_state_shows_progress_and_animation(self):
        self.chip.set_checking()
        self.assertEqual(self.chip.state, "checking")
        self.assertTrue(self.chip.isVisibleTo(self.chip.parentWidget() or self.chip))
        self.assertFalse(self.chip.bar.isHidden())
        self.assertTrue(self.chip._timer.isActive())
        self.assertTrue(self.chip.message().startswith("正在检查更新"))
        self.click()
        self.assertEqual(self.clicks, [])

    def test_result_states_stop_animation(self):
        self.chip.set_checking()
        self.chip.set_latest("1.0.7")
        self.assertEqual(self.chip.message(), "当前已是最新版本 1.0.7")
        self.assertTrue(self.chip.bar.isHidden())
        self.assertFalse(self.chip._timer.isActive())
        self.assertFalse(self.chip.actionable)
        self.chip.set_available("1.0.8")
        self.assertEqual(self.chip.message(), "发现新版本 1.0.8，可更新")
        self.assertTrue(self.chip.actionable)

    def test_available_and_error_are_clickable(self):
        self.chip.set_available("1.0.8")
        self.click()
        self.assertEqual(self.clicks, [True])
        self.chip.set_error("网络不可达")
        self.assertEqual(self.chip.message(), "检查更新失败，点击重试")
        self.assertIn("网络不可达", self.chip.toolTip())
        self.click()
        self.assertEqual(self.clicks, [True, True])

    def test_ignored_and_reset(self):
        self.chip.set_ignored("1.0.8")
        self.assertFalse(self.chip.actionable)
        self.assertIn("1.0.8", self.chip.message())
        self.chip.set_ready("1.0.8")
        self.assertEqual(self.chip.message(), "更新 1.0.8 已准备好，等待重启")
        self.assertFalse(self.chip.actionable)
        self.chip.reset()
        self.assertEqual(self.chip.state, "idle")
        self.assertEqual(self.chip.message(), "")


class HelperStageTests(unittest.TestCase):
    def prepare(self, root):
        install = root / "install"
        old = install / "versions" / "1.0.0"
        old.mkdir(parents=True)
        (old / "CodeTraceApp.exe").write_bytes(b"old")
        atomic_json(install / "current.json", {"version": "1.0.0", "entrypoint": "CodeTraceApp.exe"})
        release = root / "local" / "CodeTrace_System" / "updates" / "1.0.1"
        (release / "staged").mkdir(parents=True)
        (release / "staged" / "CodeTraceApp.exe").write_bytes(b"new")
        key = Ed25519PrivateKey.generate()
        public = base64.b64encode(key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        body = json.dumps(manifest({"CodeTraceApp.exe": b"new"})).encode()
        atomic_json(release / "manifest.json", {"payload": base64.b64encode(body).decode(),
                                                "signature": base64.b64encode(key.sign(body)).decode()})
        return install, release, public

    def run_helper(self, root, install, public, report, start):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(root / "local")}), \
                patch.object(updater, "UPDATE_PUBLIC_KEY", public), \
                patch.object(updater.sys, "executable", str(install / "CodeTraceUpdater.exe")), \
                patch.object(updater, "wait_process"), \
                patch.object(updater.subprocess, "Popen", side_effect=start):
            updater.main(["--pid", "123", "--version", "1.0.1"], report=report)

    def test_stages_are_reported_in_order(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            install, release, public = self.prepare(root)
            stages = []

            def start(*args, **kwargs):
                nonce = kwargs["env"]["CODETRACE_UPDATE_NONCE"]
                atomic_json(install / ("startup-" + nonce + ".json"), {"version": "1.0.1"})
                child = MagicMock()
                child.poll.return_value = None
                return child

            self.run_helper(root, install, public, lambda key, detail="": stages.append(key), start)
            self.assertEqual(stages, ["preparing", "waiting", "verifying", "switching", "starting", "done"])

    def test_verification_failure_stops_before_switch(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            install, release, public = self.prepare(root)
            (release / "staged" / "CodeTraceApp.exe").write_bytes(b"tampered")
            stages = []
            with self.assertRaisesRegex(UpdateError, "完整性校验失败"):
                self.run_helper(root, install, public, lambda key, detail="": stages.append(key),
                                lambda *a, **kw: self.fail("不应启动新版"))
            self.assertEqual(stages, ["preparing", "waiting", "verifying"])
            self.assertEqual(json.loads((install / "current.json").read_text())["version"], "1.0.0")


class UpdateProgressWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_stages_and_error_are_visible(self):
        window = UpdateProgressWindow(version="1.0.8", previous="1.0.7")
        try:
            self.assertIn("准备更新", window.stage_label.text())
            self.assertIn("1.0.7 → 1.0.8", window.detail_label.text())
            window.set_stage("waiting")
            self.assertIn("等待 CodeTrace 正常退出", window.stage_label.text())
            window.set_stage("starting")
            self.assertIn("正在启动新版", window.stage_label.text())
            window.show()
            window.close()  # 更新进行中不允许手动关闭
            self.assertTrue(window.isVisible())
            self.assertFalse(window.finished)
            window.fail("版本清单签名校验失败")
            self.assertTrue(window.finished)
            self.assertIn("签名校验失败", window.error_label.text())
            self.assertFalse(window.error_label.isHidden())
            self.assertFalse(window.close_button.isHidden())
            window.close()
            self.assertFalse(window.isVisible())
        finally:
            window.deleteLater()

    def test_success_marks_window_finished(self):
        window = UpdateProgressWindow(version="1.0.8", previous="1.0.7")
        try:
            window.succeed()
            self.assertTrue(window.finished)
            self.assertIn("更新完成", window.stage_label.text())
        finally:
            window.deleteLater()

    def test_unknown_stage_falls_back_to_key(self):
        window = UpdateProgressWindow()
        try:
            window.set_stage("自定义阶段")
            self.assertEqual(window.stage_label.text(), "自定义阶段")
        finally:
            window.deleteLater()


class WindowIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_main_window_exposes_update_status_entry(self):
        from main import CodeLensWindow
        with tempfile.TemporaryDirectory() as d:
            settings = QSettings(str(Path(d) / "settings.ini"), QSettings.Format.IniFormat)
            settings.setValue("guide/seen", True)
            settings.setValue("embedding/wizard_seen", "true")
            repository = Repository(Path(d) / "test.sqlite3")
            with patch("main.QSettings", return_value=settings), \
                    patch("main.Repository", return_value=repository):
                window = CodeLensWindow()
            try:
                self.assertIsInstance(window.update_status, UpdateStatusChip)
                self.assertTrue(window.update_action.isEnabled())
                window.updates.check_finished.emit("available", "1.0.8")
                self.assertEqual(window.update_status.state, "available")
                self.assertEqual(window.update_status.message(), "发现新版本 1.0.8，可更新")
                window.updates.check_started.emit()
                self.assertEqual(window.update_status.state, "checking")
                window.updates.busy_changed.emit(True)
                self.assertFalse(window.update_action.isEnabled())
                window.updates.busy_changed.emit(False)
                self.assertTrue(window.update_action.isEnabled())
            finally:
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
