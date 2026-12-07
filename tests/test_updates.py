import base64
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.storage.database import Repository
from app.storage.database_upgrade import database_version, rebuild_database, clear_invalid_indexes, recover_interrupted_rebuild
from app.storage.model_settings import MODEL_KEYS
from app.updates.update_core import (UpdateError, assemble, atomic_json, download_size, safe_path,
                             trusted_url, validate_manifest, verify_manifest, version_tuple)


def manifest(contents):
    files = [{"path": name, "size": len(body), "sha256": hashlib.sha256(body).hexdigest(),
              "url": "https://updates.uniquelu.cn/releases/1.0.1/files/" + name} for name, body in contents.items()]
    return {"format": 1, "version": "1.0.1", "platform": "windows-x64", "schema_version": 1,
            "database_policy": "compatible", "notes": "测试更新", "updater_protocol": 1,
            "entrypoint": "CodeTraceApp.exe", "files": files,
            "installer": {"size": 1, "sha256": "a" * 64, "url": "https://updates.uniquelu.cn/releases/1.0.1/setup.exe"}}


class UpdateTests(unittest.TestCase):
    def test_signature_and_tampering(self):
        key = Ed25519PrivateKey.generate()
        public = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        payload = json.dumps(manifest({"CodeTraceApp.exe": b"app"})).encode()
        env = {"payload": base64.b64encode(payload).decode(), "signature": base64.b64encode(key.sign(payload)).decode()}
        self.assertEqual(verify_manifest(json.dumps(env), public)["version"], "1.0.1")
        env["payload"] = base64.b64encode(payload + b" ").decode()
        with self.assertRaises(UpdateError):
            verify_manifest(json.dumps(env), public)

    def test_paths(self):
        for path in ("../evil", "/evil", "C:/evil", "x\\y", "a/../x", "CON", "x/", "x:stream", "a./x", "NUL.txt", "a//b"):
            with self.subTest(path=path), self.assertRaises(UpdateError):
                safe_path(path)

    def test_urls(self):
        for url in ("http://updates.uniquelu.cn/x", "https://evil.test/x", "https://updates.uniquelu.cn:52000/x", "https://user@updates.uniquelu.cn/x"):
            with self.subTest(url=url), self.assertRaises(UpdateError):
                trusted_url(url)

    def test_duplicates(self):
        m = manifest({"CodeTraceApp.exe": b"app"})
        m["files"].append(dict(m["files"][0], path="codetraceapp.exe"))
        with self.assertRaises(UpdateError):
            validate_manifest(m)

    def test_version_order(self):
        self.assertGreater(version_tuple("1.10.0"), version_tuple("1.2.0"))
        for v in ("1.0.0-beta", "../1", "01.2.3"):
            with self.assertRaises(UpdateError):
                version_tuple(v)

    def test_incremental_reuses_and_drops_removed_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            old, new, cache = [root / n for n in ("old", "new", "cache")]
            old.mkdir()
            (old / "CodeTraceApp.exe").write_bytes(b"old")
            (old / "python.dll").write_bytes(b"same")
            (old / "removed.dll").write_bytes(b"obsolete")
            content = {"CodeTraceApp.exe": b"new", "python.dll": b"same"}
            m = manifest(content)
            self.assertEqual(download_size(m, old), 3)
            calls = []
            def opener(url):
                calls.append(url)
                return io.BytesIO(content[url.rsplit("/", 1)[1]])
            assemble(m, old, new, cache, opener=opener)
            self.assertEqual(len(calls), 1)
            self.assertFalse((new / "removed.dll").exists())
            self.assertEqual((old / "CodeTraceApp.exe").read_bytes(), b"old")
            (new / "python.dll").write_bytes(b"edit")
            self.assertEqual((old / "python.dll").read_bytes(), b"same")

    def test_corrupt_download_does_not_modify_old(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            old = root / "old"
            old.mkdir()
            (old / "CodeTraceApp.exe").write_bytes(b"old")
            with self.assertRaises(UpdateError):
                assemble(manifest({"CodeTraceApp.exe": b"new"}), old, root / "new", root / "cache", opener=lambda _: io.BytesIO(b"bad"))
            self.assertEqual((old / "CodeTraceApp.exe").read_bytes(), b"old")
            self.assertEqual(list((root / "cache").rglob("*.part")), [])

    def test_missing_and_verified_cache(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            old, cache = root / "old", root / "cache"
            old.mkdir(); cache.mkdir()
            (cache / "CodeTraceApp.exe").write_bytes(b"new")
            m = manifest({"CodeTraceApp.exe": b"new"})
            self.assertEqual(download_size(m, old, cache), 0)
            assemble(m, old, root / "new", cache, opener=lambda _: self.fail("不应再次下载"))

    def test_cancel_cleans_partial(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); old = root / "old"; old.mkdir()
            count = [0]
            def check():
                count[0] += 1
                if count[0] > 4:
                    raise InterruptedError("cancelled")
            with self.assertRaises(InterruptedError):
                assemble(manifest({"CodeTraceApp.exe": b"new"}), old, root / "new", root / "cache", check=check, opener=lambda _: io.BytesIO(b"new"))
            self.assertEqual(list((root / "cache").rglob("*.part")), [])

    def test_atomic_pointer(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "current.json"
            atomic_json(path, {"version": "1.0.0"})
            atomic_json(path, {"version": "1.0.1"})
            self.assertEqual(json.loads(path.read_text())["version"], "1.0.1")
            self.assertEqual(list(Path(d).glob("*.tmp")), [])

    def test_rebuild_only_after_consent_preserves_eight_keys(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "db.sqlite3"
            repo = Repository(path)
            values = {k: "secret" if k.endswith("key") else "" for k in MODEL_KEYS}
            with repo.connection() as conn:
                conn.executemany("INSERT INTO settings VALUES (?,?)", values.items())
                conn.execute("INSERT INTO projects VALUES ('p','test','directory','src','now','now',NULL)")
            with self.assertRaises(PermissionError):
                rebuild_database(path)
            rebuild_database(path, confirmed=True)
            with closing(sqlite3.connect(path)) as conn:
                self.assertEqual(dict(conn.execute("SELECT * FROM settings")), values)
                self.assertEqual(conn.execute("SELECT count(*) FROM projects").fetchone()[0], 0)
            self.assertEqual(database_version(path), 1)
            self.assertFalse(path.with_name(path.name + ".rollback").exists())

    def test_newer_schema_is_not_modified(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "db.sqlite3"
            with closing(sqlite3.connect(path)) as conn:
                conn.execute("PRAGMA user_version=999")
            with self.assertRaises(RuntimeError):
                Repository(path)
            self.assertEqual(database_version(path), 999)

    def test_cleanup_keeps_project_sources(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "indexes").mkdir(); (root / "projects").mkdir()
            (root / "projects" / "original.py").write_text("source")
            clear_invalid_indexes(root)
            self.assertTrue((root / "projects" / "original.py").exists())
            self.assertFalse((root / "indexes").exists())

    def test_interrupted_database_rename_recovers(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "db.sqlite3"
            Repository(path)
            path.replace(path.with_name(path.name + ".rollback"))
            recover_interrupted_rebuild(path)
            self.assertEqual(database_version(path), 1)
            self.assertFalse(path.with_name(path.name + ".rollback").exists())

    def test_bootstrap_names_are_whitelisted(self):
        m = manifest({"CodeTraceApp.exe": b"app", ".bootstrap/arbitrary.exe": b"bad"})
        with self.assertRaises(UpdateError):
            validate_manifest(m)

    def test_bootstrap_reuses_fixed_entry(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            current = root / "versions" / "1.0.0"
            current.mkdir(parents=True)
            (current / "CodeTraceApp.exe").write_bytes(b"app")
            (root / "CodeTrace_System.exe").write_bytes(b"fixed")
            m = manifest({"CodeTraceApp.exe": b"app", ".bootstrap/CodeTrace_System.exe": b"fixed"})
            self.assertEqual(download_size(m, current), 0)


if __name__ == "__main__":
    unittest.main()
