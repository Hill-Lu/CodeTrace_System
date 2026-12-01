"""项目导入服务：统一处理目录导入、ZIP 解压、版本和 AST 入库。"""

from __future__ import annotations

import hashlib
import logging
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable
from uuid import uuid4

from app.storage.database import Repository
from .file_service import FileService
from app.models import ProjectVersion
from .parser_service import ParserService
from app.retrieval.relation_service import extract_symbol_relations

MAX_ZIP_FILES = 10000
MAX_ZIP_BYTES = 512 * 1024 * 1024
PARSER_VERSION = "ast-v6-conservative-relations"
logger = logging.getLogger(__name__)

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

class ProjectService:
    def __init__(self, repository: Repository, storage_root: Path, progress: Callable[[str, int, int], None] | None = None) -> None:
        self.repository, self.storage_root, self.progress = repository, storage_root, progress
        self.file_service, self.parser_service = FileService(), ParserService()

    def import_directory(self, path: Path) -> ProjectVersion:
        # 目录导入直接使用原目录作为工作区，不把数据库写回项目目录。
        path = path.resolve(strict=True)
        if not path.is_dir(): raise ValueError("项目路径不是目录")
        return self._import_workspace(path, "directory", str(path), path.name)

    def import_zip(self, path: Path) -> ProjectVersion:
        # ZIP 按文件哈希持久化，重复导入相同内容时可以复用已有版本。
        path = path.resolve(strict=True)
        if not path.is_file() or not zipfile.is_zipfile(path): raise ValueError("请选择有效的 ZIP 文件")
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > MAX_ZIP_FILES: raise ValueError("ZIP 文件包含的文件过多")
            if sum(item.file_size for item in members) > MAX_ZIP_BYTES: raise ValueError("ZIP 解压内容超过 512 MB 限制")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            project = self.repository.find_project(str(path), "zip")
            project_id = project["project_id"] if project else str(uuid4())
            target = self.storage_root / "projects" / project_id / digest
            marker = target / ".extract_complete"
            missing_workspace = False
            if project and marker.exists():
                resolved_target = target.resolve()
                for version in self.repository.list_versions(project_id):
                    old_workspace = Path(version["workspace_path"])
                    if not old_workspace.is_relative_to(resolved_target):
                        continue
                    try:
                        if not old_workspace.is_dir():
                            # stat 区分目录丢失与无权限，后者应报错而非清理缓存。
                            old_workspace.stat()
                            missing_workspace = True
                    except (FileNotFoundError, NotADirectoryError):
                        missing_workspace = True
            # A previous interrupted import can leave a partial directory. Rebuild it.
            if not marker.exists() or missing_workspace:
                if target.exists():
                    shutil.rmtree(target, ignore_errors=True)
                target.mkdir(parents=True, exist_ok=True)
                try:
                    self._safe_extract(archive, target, self.progress)
                    marker.write_text(digest, encoding="ascii")
                except Exception:
                    shutil.rmtree(target, ignore_errors=True)
                    raise
        workspace = self._project_workspace(target)
        return self._import_workspace(workspace, "zip", str(path), path.stem, project_id)

    def rescan(self, version_id: str) -> ProjectVersion:
        with self.repository.connection() as conn:
            row = conn.execute("SELECT * FROM project_versions WHERE version_id=?", (version_id,)).fetchone()
        if not row: raise ValueError("找不到项目版本")
        return self._import_workspace(Path(row["workspace_path"]), row["source_type"], row["source_path"], Path(row["workspace_path"]).name, row["project_id"])

    def _import_workspace(self, workspace: Path, source_type: str, source_path: str, project_name: str, project_id: str | None = None) -> ProjectVersion:
        workspace = workspace.resolve(strict=True)
        existing = self.repository.find_project(source_path, source_type)
        project_id = project_id or (existing["project_id"] if existing else str(uuid4()))
        now = _now()
        if not existing: self.repository.create_project(project_id, project_name, source_type, source_path, now)
        files, skipped = self.file_service.scan(workspace, lambda processed, skipped_count: self.progress("扫描文件", processed, 0) if self.progress else None)
        content_hash = f"{PARSER_VERSION}:{self.file_service.content_hash(files)}"
        old = self.repository.find_version(project_id, content_hash)
        if old and Path(old["workspace_path"]).is_dir():
            version = self._version_from_row(old, True)
            version.file_count, version.chunk_count, version.failed_count = self.repository.version_counts(version.version_id)
            version.skipped_count = skipped
            return version
        if old:
            with self.repository.connection() as conn:
                conn.execute("DELETE FROM project_versions WHERE version_id=?", (old["version_id"],))
        version = ProjectVersion(str(uuid4()), project_id, project_name, self.repository.next_version_number(project_id), source_type, source_path, str(workspace), content_hash, "scanning", now)
        self.repository.create_version(version)
        try:
            chunks, failed = [], 0
            parsed_trees = {}
            for index, file in enumerate(files, 1):
                file.version_id = version.version_id
                if file.parse_status == "failed":
                    failed += 1
                else:
                    try:
                        file_chunks, root_node = self.parser_service.parse_file_with_tree(file)
                        chunks.extend(file_chunks)
                        if root_node is not None:
                            parsed_trees[file.file_id] = root_node
                    except Exception as exc:
                        file.parse_status, file.error_message = "failed", str(exc); failed += 1
                if self.progress: self.progress(f"解析代码，已生成 {len(chunks)} 个代码块", index, len(files))
            if self.progress: self.progress("保存代码块", len(files), len(files))
            self.repository.save_records(version, files, chunks)
            # 关系属于检索增强数据；抽取异常不影响已经提交的 AST 文件版本。
            try:
                self.repository.save_symbol_relations(
                    version.version_id,
                    extract_symbol_relations(version.version_id, files, chunks, parsed_trees=parsed_trees),
                )
            except Exception as exc:
                logger.warning("symbol relation extraction skipped: %s", type(exc).__name__)
            finally:
                parsed_trees.clear()
            version.status, version.file_count, version.chunk_count = "ready", len(files), len(chunks)
            version.skipped_count, version.failed_count = skipped, failed
            return version
        except Exception:
            # 只清理本次任务尚未提交的版本，保留历史与已完成版本。
            with self.repository.connection() as conn:
                conn.execute("DELETE FROM project_versions WHERE version_id=? AND status='scanning'", (version.version_id,))
            raise

    @staticmethod
    def _version_from_row(row, reused=False) -> ProjectVersion:
        return ProjectVersion(row["version_id"], row["project_id"], row["project_name"] if "project_name" in row.keys() else Path(row["workspace_path"]).name, row["version_number"], row["source_type"], row["source_path"], row["workspace_path"], row["content_hash"], row["status"], row["imported_at"], reused=reused)

    @staticmethod
    def _project_workspace(target: Path) -> Path:
        children = [child for child in target.iterdir() if child.name != ".extract_complete"]
        if len(children) == 1 and children[0].is_dir():
            return children[0]
        return target

    @staticmethod
    def _safe_extract(archive: zipfile.ZipFile, target: Path, progress: Callable[[str, int, int], None] | None = None) -> None:
        # 解压前检查绝对路径、父目录跳转、符号链接和目标目录越界。
        root = target.resolve()
        members = archive.infolist()
        for index, info in enumerate(members, 1):
            if progress:
                progress("解压项目", index, len(members))
            name = info.filename.replace("\\", "/")
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts: raise ValueError(f"ZIP 包含不安全路径: {name}")
            if any(part in {".git", ".venv", "venv", "node_modules", "target", "bin", "out", ".gradle", ".settings", "build", "dist"} for part in path.parts):
                continue
            if path.suffix.lower() in {".class", ".jar", ".war"}:
                continue
            destination = (target / Path(*path.parts)).resolve()
            if root != destination and root not in destination.parents: raise ValueError(f"ZIP 路径越界: {name}")
            if info.is_dir(): destination.mkdir(parents=True, exist_ok=True); continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000: continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, destination.open("wb") as output:
                while data := source.read(1024 * 1024):
                    if progress:
                        progress("解压项目", index, len(members))
                    output.write(data)
