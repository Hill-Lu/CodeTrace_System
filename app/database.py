from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

from .models import CodeChunk, FileRecord, ProjectVersion

# 所有建表语句集中在这里，应用启动时会自动执行且不会覆盖已有数据。
SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
 project_id TEXT PRIMARY KEY, name TEXT NOT NULL, source_type TEXT NOT NULL CHECK(source_type IN ('directory','zip')),
 source_path TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, current_version_id TEXT
);
CREATE TABLE IF NOT EXISTS project_versions (
 version_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, version_number INTEGER NOT NULL, source_type TEXT NOT NULL,
 source_path TEXT NOT NULL, workspace_path TEXT NOT NULL, content_hash TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('scanning','ready','failed')), error_message TEXT, imported_at TEXT NOT NULL,
 UNIQUE(project_id, content_hash), FOREIGN KEY(project_id) REFERENCES projects(project_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS files (
 file_id TEXT PRIMARY KEY, version_id TEXT NOT NULL, relative_path TEXT NOT NULL, absolute_path TEXT NOT NULL,
 language TEXT NOT NULL, extension TEXT NOT NULL, size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL,
 encoding TEXT NOT NULL DEFAULT 'utf-8', parse_status TEXT NOT NULL, error_message TEXT,
 UNIQUE(version_id, relative_path), FOREIGN KEY(version_id) REFERENCES project_versions(version_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS code_chunks (
 chunk_id TEXT PRIMARY KEY, file_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, node_type TEXT NOT NULL,
 symbol_name TEXT, parent_symbol TEXT, start_line INTEGER NOT NULL CHECK(start_line >= 1),
 end_line INTEGER NOT NULL CHECK(end_line >= start_line), start_column INTEGER NOT NULL DEFAULT 0,
 end_column INTEGER NOT NULL DEFAULT 0, content TEXT NOT NULL, chunk_hash TEXT NOT NULL,
 parse_mode TEXT NOT NULL CHECK(parse_mode IN ('ast','fixed')), created_at TEXT NOT NULL,
 UNIQUE(file_id, chunk_index), FOREIGN KEY(file_id) REFERENCES files(file_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS conversations (conversation_id TEXT PRIMARY KEY, project_id TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages (message_id TEXT PRIMARY KEY, conversation_id TEXT, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidences (evidence_id TEXT PRIMARY KEY, message_id TEXT, chunk_id TEXT NOT NULL, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence_scores (score_id TEXT PRIMARY KEY, message_id TEXT, score REAL, level TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_files_version ON files(version_id);
CREATE INDEX IF NOT EXISTS idx_chunks_file ON code_chunks(file_id);
"""

class Repository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.executescript(SCHEMA)

    def connection(self) -> sqlite3.Connection:
        # 每次连接都开启外键约束，保证版本、文件和代码块不会产生孤儿记录。
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def find_project(self, source_path: str, source_type: str):
        with self.connection() as conn:
            return conn.execute("SELECT * FROM projects WHERE source_path=? AND source_type=? ORDER BY updated_at DESC LIMIT 1", (source_path, source_type)).fetchone()

    def find_version(self, project_id: str, content_hash: str):
        with self.connection() as conn:
            return conn.execute("SELECT pv.*, p.name AS project_name FROM project_versions pv JOIN projects p ON p.project_id=pv.project_id WHERE pv.project_id=? AND pv.content_hash=?", (project_id, content_hash)).fetchone()

    def create_project(self, project_id: str, name: str, source_type: str, source_path: str, now: str) -> None:
        with self.connection() as conn:
            conn.execute("INSERT INTO projects VALUES (?, ?, ?, ?, ?, ?, NULL)", (project_id, name, source_type, source_path, now, now))

    def next_version_number(self, project_id: str) -> int:
        with self.connection() as conn:
            return int(conn.execute("SELECT COALESCE(MAX(version_number),0)+1 AS n FROM project_versions WHERE project_id=?", (project_id,)).fetchone()["n"])

    def create_version(self, version: ProjectVersion) -> None:
        with self.connection() as conn:
            conn.execute("INSERT INTO project_versions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (version.version_id, version.project_id, version.version_number, version.source_type, version.source_path, version.workspace_path, version.content_hash, version.status, None, version.imported_at))

    def save_records(self, version: ProjectVersion, files: Iterable[FileRecord], chunks: Iterable[CodeChunk]) -> None:
        # 文件和代码块在同一个事务中写入，任何异常都会整体回滚。
        files, chunks = list(files), list(chunks)
        with self.connection() as conn:
            conn.executemany("INSERT INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [(f.file_id, version.version_id, f.relative_path, f.absolute_path, f.language, f.extension, f.size_bytes, f.sha256, f.encoding, f.parse_status, f.error_message) for f in files])
            conn.executemany("INSERT INTO code_chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [(c.chunk_id, c.file_id, c.chunk_index, c.node_type, c.symbol_name, c.parent_symbol, c.start_line, c.end_line, c.start_column, c.end_column, c.content, c.chunk_hash, c.parse_mode, c.created_at) for c in chunks])
            conn.execute("UPDATE project_versions SET status='ready' WHERE version_id=?", (version.version_id,))
            conn.execute("UPDATE projects SET current_version_id=?, updated_at=? WHERE project_id=?", (version.version_id, version.imported_at, version.project_id))

    def list_files(self, version_id: str):
        with self.connection() as conn:
            return conn.execute("SELECT * FROM files WHERE version_id=? ORDER BY relative_path", (version_id,)).fetchall()

    def list_chunks(self, version_id: str):
        with self.connection() as conn:
            return conn.execute("SELECT c.*, f.relative_path, f.absolute_path, f.language FROM code_chunks c JOIN files f ON f.file_id=c.file_id WHERE f.version_id=? ORDER BY f.relative_path, c.start_line", (version_id,)).fetchall()

