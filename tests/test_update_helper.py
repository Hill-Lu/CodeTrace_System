import base64
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import MagicMock, patch
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from app.updates.update_core import atomic_json
from tools import updater
from tests.test_updates import manifest


class HelperLifecycleTests(TestCase):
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
        public = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        body = json.dumps(manifest({"CodeTraceApp.exe": b"new"})).encode()
        atomic_json(release / "manifest.json", {"payload": base64.b64encode(body).decode(), "signature": base64.b64encode(key.sign(body)).decode()})
        return install, release, public

    def run_helper(self, root, install, public, start):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(root / "local")}), patch.object(updater, "UPDATE_PUBLIC_KEY", public), patch.object(updater.sys, "executable", str(install / "CodeTraceUpdater.exe")), patch.object(updater.sys, "argv", ["updater", "--pid", "123", "--version", "1.0.1"]), patch.object(updater, "wait_process"), patch.object(updater.subprocess, "Popen", side_effect=start):
            updater.main()

    def test_exited_new_process_rolls_back(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); install, release, public = self.prepare(root)
            child = MagicMock(); child.poll.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "恢复旧版本"):
                self.run_helper(root, install, public, lambda *a, **kw: child)
            self.assertEqual(json.loads((install / "current.json").read_text())["version"], "1.0.0")
            self.assertTrue((install / "versions" / "1.0.0").exists())
            self.assertTrue(release.exists())

    def test_process_launch_error_restores_pointer(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); install, release, public = self.prepare(root)
            count = [0]
            def start(*args, **kwargs):
                count[0] += 1
                if count[0] == 1:
                    raise OSError("simulated")
                return MagicMock()
            with self.assertRaisesRegex(RuntimeError, "无法启动"):
                self.run_helper(root, install, public, start)
            self.assertEqual(json.loads((install / "current.json").read_text())["version"], "1.0.0")

    def test_success_handshake_cleans_old_version_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); install, release, public = self.prepare(root)
            unrelated = install / "unrelated.txt"; unrelated.write_text("keep")
            def start(*args, **kwargs):
                nonce = kwargs["env"]["CODETRACE_UPDATE_NONCE"]
                atomic_json(install / ("startup-" + nonce + ".json"), {"version": "1.0.1"})
                child = MagicMock(); child.poll.return_value = None
                return child
            self.run_helper(root, install, public, start)
            self.assertEqual(json.loads((install / "current.json").read_text())["version"], "1.0.1")
            self.assertFalse((install / "versions" / "1.0.0").exists())
            self.assertTrue((install / "versions" / "1.0.1").exists())
            self.assertTrue(unrelated.exists())
            self.assertFalse(release.exists())
