"""文件扫描服务：筛选支持的源码并计算文件摘要。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Callable
from uuid import uuid4

from app.models import FileRecord


LANGUAGES = {
    ".py": "python",
    ".java": "java",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
}
IGNORED_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", "build", "dist",
    ".idea", ".settings", ".next", ".gradle", "target", "bin", "out",
}
MAX_SOURCE_BYTES = 2 * 1024 * 1024


class FileService:
    def scan(self, workspace_path: Path, progress: Callable[[int, int], None] | None = None) -> tuple[list[FileRecord], int]:
        # 只扫描四种目标语言，并跳过构建产物、依赖目录和符号链接。
        root = workspace_path.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("项目路径不是目录")
        records: list[FileRecord] = []
        skipped = 0
        processed = 0
        for folder, dirs, names in os.walk(root, followlinks=False):
            if progress:
                progress(processed, skipped)
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not (Path(folder) / d).is_symlink())
            for name in sorted(names):
                if progress:
                    progress(processed, skipped)
                path = Path(folder) / name
                if path.is_symlink():
                    skipped += 1
                    continue
                ext = path.suffix.lower()
                if ext not in LANGUAGES:
                    skipped += 1
                    continue
                relative_path = path.relative_to(root).as_posix()
                language = LANGUAGES[ext]
                processed += 1
                try:
                    size = path.stat().st_size
                    if size > MAX_SOURCE_BYTES:
                        raise ValueError(f"文件超过 {MAX_SOURCE_BYTES // (1024 * 1024)} MB 限制")
                    raw = path.read_bytes()
                    if b"\x00" in raw:
                        raise ValueError("文件包含二进制数据")
                    digest = hashlib.sha256(raw).hexdigest()
                    # 优先按 UTF-8 读取，失败后兼容常见中文 Windows 编码。
                    try:
                        content = raw.decode("utf-8-sig")
                        encoding = "utf-8-sig"
                    except UnicodeDecodeError:
                        content = raw.decode("gb18030")
                        encoding = "gb18030"
                    record = FileRecord(str(uuid4()), "", relative_path, str(path), language, ext, size, digest, encoding, content=content)
                except (OSError, UnicodeError, ValueError) as exc:
                    record = FileRecord(str(uuid4()), "", relative_path, str(path), language, ext, 0, "", parse_status="failed", error_message=str(exc))
                records.append(record)
                if progress:
                    progress(processed, skipped)
        return records, skipped

    @staticmethod
    def content_hash(records: list[FileRecord]) -> str:
        digest = hashlib.sha256()
        for record in sorted(records, key=lambda item: item.relative_path):
            digest.update(record.relative_path.encode("utf-8"))
            digest.update(b"\x00")
            digest.update(record.sha256.encode("ascii"))
            digest.update(b"\x00")
        return digest.hexdigest()

