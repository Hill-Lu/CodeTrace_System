"""FileService 边界分支回归用例（质量报告附录 B 正式并入套件）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.projects.file_service import MAX_SOURCE_BYTES, FileService


class FileServiceGapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / "project"
        self.project.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def scan(self):
        return FileService().scan(self.project)

    def test_ignored_directories_and_unsupported_files_are_skipped(self):
        for folder in (".git", "node_modules", "__pycache__", "dist"):
            target = self.project / folder
            target.mkdir()
            (target / "ignored.py").write_text("def ignored():\n    return 0\n", encoding="utf-8")
        source = self.project / "src"
        source.mkdir()
        (source / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
        (self.project / "notes.md").write_text("# 说明\n", encoding="utf-8")

        records, skipped = self.scan()

        self.assertEqual([record.relative_path for record in records], ["src/app.py"])
        self.assertEqual(skipped, 1)
        self.assertEqual(records[0].language, "python")
        self.assertEqual(records[0].encoding, "utf-8-sig")
        self.assertEqual(records[0].parse_status, "parsed")
        self.assertIn("def run", records[0].content)

    def test_oversized_file_is_reported_without_reading_content(self):
        oversized = self.project / "large.py"
        oversized.write_bytes(b"#" * (MAX_SOURCE_BYTES + 1))

        records, _skipped = self.scan()

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].parse_status, "failed")
        self.assertEqual(records[0].size_bytes, 0)
        self.assertEqual(records[0].error_message, "文件超过 2 MB 限制")

    def test_binary_file_is_reported_as_failed(self):
        binary = self.project / "binary.py"
        binary.write_bytes(b"def broken():\n    return 1\n\x00\x01\x02")

        records, _skipped = self.scan()

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].parse_status, "failed")
        self.assertEqual(records[0].error_message, "文件包含二进制数据")

    def test_gb18030_file_falls_back_and_keeps_chinese_content(self):
        legacy = self.project / "legacy.py"
        legacy.write_bytes("# 中文注释\ndef 名字():\n    return 1\n".encode("gb18030"))

        records, _skipped = self.scan()

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].encoding, "gb18030")
        self.assertEqual(records[0].parse_status, "parsed")
        self.assertIn("中文注释", records[0].content)
        self.assertIn("def 名字", records[0].content)

    def test_non_directory_path_raises_value_error(self):
        regular_file = self.root / "not_a_directory.py"
        regular_file.write_text("def run():\n    return 1\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "项目路径不是目录"):
            FileService().scan(regular_file)

    def test_content_hash_is_order_independent_and_path_sensitive(self):
        (self.project / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
        (self.project / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
        records, _skipped = self.scan()

        self.assertEqual(FileService.content_hash(records),
                         FileService.content_hash(list(reversed(records))))
        renamed = [type(record)(**{**record.__dict__, "relative_path": "renamed.py"})
                   for record in records]
        self.assertNotEqual(FileService.content_hash(records), FileService.content_hash(renamed))


if __name__ == "__main__":
    unittest.main()
