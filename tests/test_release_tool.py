"""发布与打包脚本的纯逻辑校验测试（质量报告 A-04）。"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.updates.release import VERSION
from app.updates.update_core import verify_manifest
from tools import build_windows, release as release_tool


class ReleaseToolFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.keys = self.root / "keys"
        self.app = self.root / "app"
        self.bootstrap = self.root / "bootstrap"
        self.output = self.root / "output"
        self.installer = self.root / "CodeTrace_System-Setup.exe"
        self.notes = self.root / "notes.md"

        self.app.mkdir()
        (self.app / "CodeTraceApp.exe").write_bytes(b"MZ application")
        (self.app / "assets").mkdir()
        (self.app / "assets" / "logo.txt").write_text("logo", encoding="utf-8")
        self.bootstrap.mkdir()
        (self.bootstrap / "CodeTrace_System.exe").write_bytes(b"MZ launcher")
        (self.bootstrap / "CodeTraceUpdater.exe").write_bytes(b"MZ updater")
        self.installer.write_bytes(b"MZ setup")
        self.notes.write_text("本期修复与改进说明。", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def run_keygen(self):
        with patch.object(sys, "argv", ["release.py", "keygen", "--directory", str(self.keys)]), \
                redirect_stdout(io.StringIO()):
            release_tool.main()

    def run_publish(self, app_directory=None, output=None):
        arguments = [
            "release.py", "publish",
            "--private-key", str(self.keys / "release.private.key"),
            "--app-directory", str(app_directory or self.app),
            "--installer", str(self.installer),
            "--notes", str(self.notes),
            "--output", str(output or self.output),
            "--bootstrap-directory", str(self.bootstrap),
        ]
        with patch.object(sys, "argv", arguments), redirect_stdout(io.StringIO()):
            release_tool.main()


class KeygenTests(ReleaseToolFixture):
    def test_keygen_writes_pkcs8_private_key_and_32_byte_public_key(self):
        self.run_keygen()

        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        private_bytes = (self.keys / "release.private.key").read_bytes()
        private_key = serialization.load_pem_private_key(private_bytes, password=None)
        self.assertIsInstance(private_key, Ed25519PrivateKey)
        self.assertIn(b"BEGIN PRIVATE KEY", private_bytes)

        public_text = (self.keys / "release.public.key").read_text(encoding="ascii").strip()
        public_bytes = base64.b64decode(public_text, validate=True)
        self.assertEqual(len(public_bytes), 32)
        self.assertEqual(
            public_bytes,
            private_key.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw),
        )

    def test_keygen_refuses_to_overwrite_existing_private_key(self):
        self.run_keygen()
        original = (self.keys / "release.private.key").read_bytes()

        with self.assertRaises(FileExistsError):
            self.run_keygen()

        self.assertEqual((self.keys / "release.private.key").read_bytes(), original)


class PublishTests(ReleaseToolFixture):
    def setUp(self):
        super().setUp()
        self.run_keygen()
        self.public_key = (self.keys / "release.public.key").read_text(encoding="ascii").strip()

    def test_publish_produces_signed_manifest_without_private_key(self):
        self.run_publish()

        release_dir = self.output / "releases" / VERSION
        manifest = verify_manifest((release_dir / "manifest.json").read_text(encoding="utf-8"),
                                   self.public_key)
        self.assertEqual(manifest["version"], VERSION)
        self.assertEqual(manifest["entrypoint"], "CodeTraceApp.exe")
        self.assertEqual(manifest["database_policy"], "compatible")
        self.assertEqual(manifest["notes"], self.notes.read_text(encoding="utf-8"))
        paths = {item["path"] for item in manifest["files"]}
        self.assertIn("CodeTraceApp.exe", paths)
        self.assertIn("assets/logo.txt", paths)
        self.assertIn(".bootstrap/CodeTrace_System.exe", paths)
        self.assertIn("installer", manifest)

        stable = json.loads((self.output / "stable.json").read_text(encoding="utf-8"))
        self.assertEqual(stable, json.loads(
            (release_dir / "manifest.json").read_text(encoding="utf-8")))
        self.assertTrue((release_dir / "files" / ".bootstrap" / "CodeTraceUpdater.exe").is_file())
        self.assertTrue((release_dir / "files" / "assets" / "logo.txt").is_file())
        self.assertFalse((release_dir / "files" / "release.private.key").exists())

        for path in self.output.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"PRIVATE KEY", path.read_bytes(), path.name)

    def test_publish_refuses_to_overwrite_released_version(self):
        (self.output / "releases" / VERSION).mkdir(parents=True)

        with self.assertRaisesRegex(ValueError, "发布版本不可覆盖"):
            self.run_publish()

    def test_publish_rejects_user_data_and_key_files(self):
        for name in ("cache.sqlite3", "release.key", "signing.pem", "debug.KEY"):
            with self.subTest(name=name):
                polluted = self.root / f"app-{name.replace('.', '-')}"
                polluted.mkdir()
                (polluted / "CodeTraceApp.exe").write_bytes(b"MZ application")
                (polluted / name).write_bytes(b"secret")
                with self.assertRaisesRegex(ValueError, "用户数据或密钥"):
                    self.run_publish(app_directory=polluted)

    def test_publish_rejects_user_data_directories(self):
        for folder in ("data", "projects", "indexes"):
            with self.subTest(folder=folder):
                polluted = self.root / f"app-{folder}-dir"
                polluted.mkdir()
                (polluted / "CodeTraceApp.exe").write_bytes(b"MZ application")
                (polluted / folder).mkdir()
                (polluted / folder / "dump.bin").write_bytes(b"user data")
                with self.assertRaisesRegex(ValueError, "用户数据或密钥"):
                    self.run_publish(app_directory=polluted)

    def test_publish_rejects_symlinked_file(self):
        link = self.app / "linked.txt"
        try:
            os.symlink(self.notes, link)
        except (OSError, NotImplementedError):
            self.skipTest("当前账户无法创建符号链接（需开发者模式或管理员权限）")

        with self.assertRaisesRegex(ValueError, "不允许符号链接"):
            self.run_publish()


class BuildWindowsGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.machine = SimpleNamespace(
            system=lambda: "Windows",
            machine=lambda: "AMD64",
        )
        self.python = SimpleNamespace(version_info=(3, 13, 12), executable="python.exe")
        self.run = patch.object(build_windows, "run").start()
        self.addCleanup(patch.stopall)
        patch.object(build_windows, "platform", self.machine).start()
        patch.object(build_windows, "sys", self.python).start()
        patch.object(build_windows, "ROOT", self.root).start()

    def tearDown(self):
        self.temp.cleanup()

    def build(self, *arguments):
        with patch.object(sys, "argv", ["build_windows.py", *arguments]), \
                redirect_stdout(io.StringIO()):
            build_windows.main()

    def write_public_key(self, payload: bytes) -> Path:
        path = self.root / "release.public.key"
        path.write_text(base64.b64encode(payload).decode("ascii"), encoding="ascii")
        return path

    def test_release_build_requires_public_key(self):
        with self.assertRaisesRegex(RuntimeError, "正式构建必须配置发布公钥"):
            self.build()
        self.run.assert_not_called()

    def test_invalid_public_key_length_is_rejected(self):
        key = self.write_public_key(b"too-short")
        with self.assertRaisesRegex(ValueError, "发布公钥格式错误"):
            self.build("--public-key", str(key))
        self.run.assert_not_called()

    def test_development_build_registers_entry_layout_without_invoking_pyinstaller(self):
        dist = self.root / "dist"
        (dist / "CodeTraceApp").mkdir(parents=True)
        (dist / "CodeTraceApp" / "CodeTraceApp.exe").write_bytes(b"MZ application")
        (dist / "CodeTrace_System.exe").write_bytes(b"MZ launcher")
        (dist / "CodeTraceUpdater.exe").write_bytes(b"MZ updater")

        self.build("--development")

        commands = [call.args for call in self.run.call_args_list]
        self.assertEqual(len(commands), 3)
        self.assertEqual({Path(command[-1]).relative_to(self.root).as_posix() for command in commands},
                         {"main.py", "tools/launcher.py", "tools/updater.py"})
        hook = self.root / "build" / "release_key_hook.py"
        self.assertTrue(hook.is_file())
        self.assertIn("UPDATE_PUBLIC_KEY = ''", hook.read_text(encoding="utf-8"))

        layout = self.root / "release-output" / "install"
        self.assertTrue((layout / "versions" / VERSION / "CodeTraceApp.exe").is_file())
        self.assertTrue((layout / "CodeTrace_System.exe").is_file())
        self.assertTrue((layout / "CodeTraceUpdater.exe").is_file())
        self.assertEqual(json.loads((layout / "current.json").read_text(encoding="utf-8")),
                         {"version": VERSION, "entrypoint": "CodeTraceApp.exe"})
        self.assertEqual((layout / "codetrace-install.marker").read_text(encoding="ascii"),
                         "CodeTrace_System")

    def test_existing_layout_requires_refresh_flag(self):
        layout = self.root / "release-output" / "install"
        (layout / "versions" / VERSION).mkdir(parents=True)
        (layout / "codetrace-install.marker").write_text("CodeTrace_System", encoding="ascii")
        dist = self.root / "dist"
        (dist / "CodeTraceApp").mkdir(parents=True)

        with self.assertRaisesRegex(RuntimeError, "已有组装目录"):
            self.build("--development")


class BuildWindowsEnvironmentGuardTests(unittest.TestCase):
    def test_non_windows_build_is_refused(self):
        with patch.object(build_windows, "platform",
                          SimpleNamespace(system=lambda: "Linux", machine=lambda: "x86_64")):
            with self.assertRaisesRegex(RuntimeError, "必须在 Windows x64 构建"):
                with patch.object(sys, "argv", ["build_windows.py", "--development"]):
                    build_windows.main()

    def test_python_version_must_be_pinned(self):
        with patch.object(build_windows, "platform",
                          SimpleNamespace(system=lambda: "Windows", machine=lambda: "AMD64")), \
                patch.object(build_windows, "sys",
                             SimpleNamespace(version_info=(3, 12, 0), executable="python.exe")):
            with self.assertRaisesRegex(RuntimeError, "锁定构建环境"):
                with patch.object(sys, "argv", ["build_windows.py", "--development"]):
                    build_windows.main()


if __name__ == "__main__":
    unittest.main()
