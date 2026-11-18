import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, patch
from tools import launcher


class LauncherTests(TestCase):
    def test_retry_delayed_image_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pending = root / "CodeTraceUpdater.pending.exe"
            pending.write_bytes(b"new")
            actual = launcher.os.replace
            attempts = []
            def replace(source, target):
                attempts.append(1)
                if len(attempts) < 3:
                    raise PermissionError("image still mapped")
                actual(source, target)
            with patch.object(launcher.os, "replace", side_effect=replace), patch.object(launcher.time, "sleep"), patch.object(launcher, "refresh_shell_icon") as refresh:
                launcher.maintenance(root)
            self.assertEqual(len(attempts), 3)
            self.assertEqual((root / "CodeTraceUpdater.exe").read_bytes(), b"new")
            self.assertFalse(pending.exists())
            refresh.assert_called_once_with(root / "CodeTrace_System.exe")

    def test_timeout_preserves_pending_and_old(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "CodeTraceUpdater.pending.exe").write_bytes(b"new")
            (root / "CodeTraceUpdater.exe").write_bytes(b"old")
            with patch.object(launcher.os, "replace", side_effect=PermissionError("locked")):
                with self.assertRaises(PermissionError):
                    launcher.maintenance(root, retry_timeout=0)
            self.assertEqual((root / "CodeTraceUpdater.exe").read_bytes(), b"old")
            self.assertEqual((root / "CodeTraceUpdater.pending.exe").read_bytes(), b"new")

    def test_maintenance_error_is_not_startup_corruption(self):
        with patch.object(launcher, "maintenance", side_effect=PermissionError("locked")), patch.object(launcher, "log_error", return_value=Path("log")), patch.object(launcher, "show_error") as error, patch.object(launcher, "read_pointer") as pointer:
            self.assertEqual(launcher.main(["--maintenance-only", "--wait-pid", "123"]), 1)
            pointer.assert_not_called()
            self.assertIn("更新收尾未完成", error.call_args.args[0])
            self.assertNotIn("版本信息损坏", error.call_args.args[0])

    def test_pending_failure_does_not_block_existing_app(self):
        with patch.object(launcher, "maintenance", side_effect=PermissionError("locked")), patch.object(launcher, "log_error"), patch.object(launcher, "read_pointer", return_value={"version": "1.0.2", "entrypoint": "CodeTraceApp.exe"}), patch.object(launcher.subprocess, "Popen") as start, patch.object(launcher, "show_error") as error:
            self.assertEqual(launcher.main([]), 0)
            start.assert_called_once()
            error.assert_not_called()

    @skipUnless(os.name == "nt", "Windows image-sharing regression")
    def test_real_windows_file_lock_is_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "CodeTraceUpdater.exe").write_bytes(b"old")
            (root / "CodeTraceUpdater.pending.exe").write_bytes(b"new")
            script = "import ctypes,sys,time; k=ctypes.windll.kernel32; k.CreateFileW.restype=ctypes.c_void_p; h=k.CreateFileW(sys.argv[1],0x80000000,3,None,3,0,None); assert h not in (None,ctypes.c_void_p(-1).value); print('ready',flush=True); time.sleep(1); k.CloseHandle.argtypes=[ctypes.c_void_p]; k.CloseHandle(h)"
            holder = subprocess.Popen([sys.executable, "-c", script, str(root / "CodeTraceUpdater.exe")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline().strip(), "ready")
                with patch.object(launcher, "refresh_shell_icon"):
                    launcher.maintenance(root, retry_timeout=5)
                self.assertEqual((root / "CodeTraceUpdater.exe").read_bytes(), b"new")
            finally:
                holder.communicate(timeout=10)


class NativeDialogIconTests(TestCase):
    def test_native_error_keeps_error_symbol_and_sets_caption_icon(self):
        from app.runtime import windows_support
        windll = MagicMock()
        user = windll.user32
        windll.kernel32.GetModuleHandleW.return_value = 789
        windll.kernel32.GetCurrentThreadId.return_value = 7
        user.LoadImageW.return_value = 456
        user.SetWindowsHookExW.return_value = 123
        user.CallNextHookEx.return_value = 0
        def display(*args):
            callback = user.SetWindowsHookExW.call_args.args[1]
            callback(5, 1234, 0)
            return 1
        user.MessageBoxW.side_effect = display
        with patch.object(windows_support.ctypes, "windll", windll):
            windows_support.show_error("test")
        self.assertEqual(user.SendMessageW.call_count, 2)
        self.assertEqual(user.MessageBoxW.call_args.args[3], 16)
        user.UnhookWindowsHookEx.assert_called_once_with(123)


class ApplicationIconTests(TestCase):
    def test_main_and_dialog_inherit_application_icon(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox
        from ui.application_icon import apply_application_icon
        app = QApplication.instance() or QApplication([])
        apply_application_icon(app)
        window = QMainWindow()
        dialog = QMessageBox(window)
        self.assertFalse(window.windowIcon().isNull())
        self.assertFalse(dialog.windowIcon().isNull())
        self.assertEqual(dialog.windowIcon().cacheKey(), app.windowIcon().cacheKey())
        window.close()
