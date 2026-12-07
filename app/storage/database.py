from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterable, Iterator
from contextlib import contextmanager

from app.models import (
    CodeChunk, FileRecord, ProjectVersion, EMBEDDING_TEXT_VERSION,
    FIXED_LINE_CHUNK_MODE, STRUCTURED_CHUNK_MODE,
)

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
CREATE TABLE IF NOT EXISTS project_history (
 project_id TEXT PRIMARY KEY, last_opened_at TEXT, hidden INTEGER NOT NULL DEFAULT 0 CHECK(hidden IN (0,1)),
 FOREIGN KEY(project_id) REFERENCES projects(project_id) ON DELETE CASCADE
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
 parse_mode TEXT NOT NULL CHECK(parse_mode IN ('结构化分块','固定行分块')), created_at TEXT NOT NULL,
 UNIQUE(file_id, chunk_index), FOREIGN KEY(file_id) REFERENCES files(file_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS conversations (
 conversation_id TEXT PRIMARY KEY, project_id TEXT, version_id TEXT, created_at TEXT NOT NULL, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS messages (message_id TEXT PRIMARY KEY, conversation_id TEXT, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL, turn_id TEXT);
CREATE TABLE IF NOT EXISTS evidences (evidence_id TEXT PRIMARY KEY, message_id TEXT, chunk_id TEXT NOT NULL, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence_scores (score_id TEXT PRIMARY KEY, message_id TEXT, score REAL, level TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vector_indexes (
 index_id TEXT PRIMARY KEY, version_id TEXT NOT NULL, model TEXT NOT NULL, dimensions INTEGER NOT NULL,
 index_path TEXT NOT NULL, chunk_count INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('building','ready','failed')),
 error_message TEXT, created_at TEXT NOT NULL, text_version INTEGER NOT NULL DEFAULT 0,
 UNIQUE(version_id, model, dimensions),
 FOREIGN KEY(version_id) REFERENCES project_versions(version_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS embeddings (
 embedding_id TEXT PRIMARY KEY, index_id TEXT NOT NULL, chunk_id TEXT NOT NULL, chunk_hash TEXT NOT NULL,
 vector_row INTEGER NOT NULL, dimensions INTEGER NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(index_id, chunk_id, chunk_hash),
 FOREIGN KEY(index_id) REFERENCES vector_indexes(index_id) ON DELETE CASCADE,
 FOREIGN KEY(chunk_id) REFERENCES code_chunks(chunk_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS embedding_cache (
 cache_key TEXT PRIMARY KEY, embedding_input_hash TEXT NOT NULL, model TEXT NOT NULL,
 dimensions INTEGER NOT NULL, text_version INTEGER NOT NULL, vector_data BLOB NOT NULL,
 vector_length INTEGER NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(embedding_input_hash, model, dimensions, text_version)
);
CREATE TABLE IF NOT EXISTS symbol_relations (
 relation_id TEXT PRIMARY KEY, version_id TEXT NOT NULL, source_chunk_id TEXT NOT NULL,
 relation_type TEXT NOT NULL, target_symbol TEXT NOT NULL, target_chunk_id TEXT,
 confidence REAL NOT NULL, created_at TEXT NOT NULL,
 FOREIGN KEY(version_id) REFERENCES project_versions(version_id) ON DELETE CASCADE,
 FOREIGN KEY(source_chunk_id) REFERENCES code_chunks(chunk_id) ON DELETE CASCADE,
 FOREIGN KEY(target_chunk_id) REFERENCES code_chunks(chunk_id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS answer_assessments (
 message_id TEXT PRIMARY KEY, version_id TEXT, algorithm_version TEXT NOT NULL,
 score_mode TEXT NOT NULL, reliability_score REAL, reliability_level TEXT NOT NULL,
 details_json TEXT NOT NULL, created_at TEXT NOT NULL,
 FOREIGN KEY(message_id) REFERENCES messages(message_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS answer_aspects (
 message_id TEXT NOT NULL, aspect_id TEXT NOT NULL, text TEXT NOT NULL,
 weight REAL NOT NULL, status TEXT NOT NULL, missing_reason TEXT,
 PRIMARY KEY(message_id, aspect_id), FOREIGN KEY(message_id) REFERENCES messages(message_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS evidence_assessments (
 message_id TEXT NOT NULL, chunk_id TEXT NOT NULL, role TEXT NOT NULL,
 support_score REAL NOT NULL, details_json TEXT NOT NULL,
 PRIMARY KEY(message_id, chunk_id), FOREIGN KEY(message_id) REFERENCES messages(message_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS assessment_failures (
 failure_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, version_id TEXT,
 source TEXT NOT NULL, model TEXT NOT NULL, batch_id TEXT NOT NULL,
 chunk_id TEXT, stage TEXT NOT NULL, reason_code TEXT NOT NULL,
 reason TEXT NOT NULL, exception_type TEXT, http_status INTEGER,
 created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assessment_failures_run ON assessment_failures(run_id);
CREATE INDEX IF NOT EXISTS idx_assessment_failures_version ON assessment_failures(version_id);
CREATE TABLE IF NOT EXISTS model_runtime_profiles (
 connection_hash TEXT NOT NULL, model TEXT NOT NULL, successful_batch_budget INTEGER NOT NULL,
 last_overflow_at TEXT, last_success_at TEXT, PRIMARY KEY(connection_hash, model)
);
CREATE INDEX IF NOT EXISTS idx_files_version ON files(version_id);
CREATE INDEX IF NOT EXISTS idx_chunks_file ON code_chunks(file_id);
CREATE INDEX IF NOT EXISTS idx_chunks_symbol ON code_chunks(symbol_name);
CREATE INDEX IF NOT EXISTS idx_chunks_parent ON code_chunks(parent_symbol);
CREATE INDEX IF NOT EXISTS idx_files_version_path ON files(version_id, relative_path);
CREATE INDEX IF NOT EXISTS idx_relations_source ON symbol_relations(version_id, source_chunk_id);
CREATE INDEX IF NOT EXISTS idx_relations_target ON symbol_relations(version_id, target_chunk_id);
CREATE INDEX IF NOT EXISTS idx_embedding_cache_lookup ON embedding_cache(embedding_input_hash, model, dimensions, text_version);
CREATE INDEX IF NOT EXISTS idx_embeddings_row ON embeddings(index_id, vector_row);
CREATE INDEX IF NOT EXISTS idx_messages_conv_created ON messages(conversation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_turn ON messages(conversation_id, turn_id);
CREATE INDEX IF NOT EXISTS idx_conversations_proj_ver ON conversations(project_id, version_id);
CREATE INDEX IF NOT EXISTS idx_evidences_message ON evidences(message_id);
"""

class Repository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            self._configure_wal(conn)
            from app.updates.release import SCHEMA_VERSION
            if conn.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                raise RuntimeError("数据库由更新版本创建，请使用兼容的新版本程序")
            # 旧库先补齐索引依赖的历史列，否则 SCHEMA 中的建索引语句会失败。
            self._migrate_message_turn_ids(conn)
            version_column_added = self._add_conversation_version_column(conn)
            conn.executescript(SCHEMA)
            self._migrate_chunk_modes(conn)
            conn.execute("INSERT OR IGNORE INTO project_history(project_id) SELECT project_id FROM projects")
            self._migrate_conversation_versions(conn, version_column_added)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(vector_indexes)")}
            if "text_version" not in columns:
                conn.execute("ALTER TABLE vector_indexes ADD COLUMN text_version INTEGER NOT NULL DEFAULT 0")
            # Validate the runtime schema before registering a legacy database baseline.
            if conn.execute("PRAGMA user_version").fetchone()[0] == 0 and conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise RuntimeError("数据库外键完整性校验失败，未登记结构版本")
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @staticmethod
    def _migrate_chunk_modes(conn: sqlite3.Connection) -> None:
        """将旧库的 ast/fixed 枚举及约束迁移为中文分块方式。"""
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='code_chunks'"
        ).fetchone()
        table_sql = str(row["sql"] or "") if row else ""
        if "'ast'" not in table_sql and "'fixed'" not in table_sql:
            return

        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.executescript(f"""
            BEGIN IMMEDIATE;
            DROP TABLE IF EXISTS code_chunks_mode_migration;
            CREATE TABLE code_chunks_mode_migration (
             chunk_id TEXT PRIMARY KEY, file_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, node_type TEXT NOT NULL,
             symbol_name TEXT, parent_symbol TEXT, start_line INTEGER NOT NULL CHECK(start_line >= 1),
             end_line INTEGER NOT NULL CHECK(end_line >= start_line), start_column INTEGER NOT NULL DEFAULT 0,
             end_column INTEGER NOT NULL DEFAULT 0, content TEXT NOT NULL, chunk_hash TEXT NOT NULL,
             parse_mode TEXT NOT NULL CHECK(parse_mode IN ('{STRUCTURED_CHUNK_MODE}','{FIXED_LINE_CHUNK_MODE}')),
             created_at TEXT NOT NULL, UNIQUE(file_id, chunk_index),
             FOREIGN KEY(file_id) REFERENCES files(file_id) ON DELETE CASCADE
            );
            INSERT INTO code_chunks_mode_migration
            SELECT chunk_id, file_id, chunk_index, node_type, symbol_name, parent_symbol,
                   start_line, end_line, start_column, end_column, content, chunk_hash,
                   CASE parse_mode
                       WHEN 'ast' THEN '{STRUCTURED_CHUNK_MODE}'
                       WHEN 'fixed' THEN '{FIXED_LINE_CHUNK_MODE}'
                       ELSE parse_mode
                   END,
                   created_at
            FROM code_chunks;
            DROP TABLE code_chunks;
            ALTER TABLE code_chunks_mode_migration RENAME TO code_chunks;
            CREATE INDEX IF NOT EXISTS idx_chunks_file ON code_chunks(file_id);
            CREATE INDEX IF NOT EXISTS idx_chunks_symbol ON code_chunks(symbol_name);
            CREATE INDEX IF NOT EXISTS idx_chunks_parent ON code_chunks(parent_symbol);
            COMMIT;
            """)
        finally:
            conn.execute("PRAGMA foreign_keys = ON")

    @staticmethod
    def _add_conversation_version_column(conn: sqlite3.Connection) -> bool:
        """在 SCHEMA 建索引之前给旧库 conversations 补 version_id 列。

        只加列、不回填，回填仍由 _migrate_conversation_versions 统一完成；
        否则 SCHEMA 里的 idx_conversations_proj_ver 会在旧库上直接报错。
        """
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(conversations)")}
        if not columns or "version_id" in columns:
            return False
        conn.execute("ALTER TABLE conversations ADD COLUMN version_id TEXT")
        return True

    @staticmethod
    def _migrate_conversation_versions(conn: sqlite3.Connection, version_column_added: bool = False) -> None:
        """给会话补上版本维度，只在不破坏旧数据的前提下原地加列并回填。

        旧版本没有记录会话所属版本。回填只在该会话的全部回答都指向同一个版本时
        进行；跨版本或没有评估记录的旧会话保持未关联，既不删除也不猜测归属。
        """
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(conversations)")}
        if not columns:
            return
        if "version_id" not in columns:
            conn.execute("ALTER TABLE conversations ADD COLUMN version_id TEXT")
            version_column_added = True
        if "updated_at" not in columns:
            conn.execute("ALTER TABLE conversations ADD COLUMN updated_at TEXT")
        conn.execute("UPDATE conversations SET updated_at=created_at WHERE updated_at IS NULL")
        if not version_column_added:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_conversations_proj_ver ON conversations(project_id, version_id)")
            return
        rows = conn.execute(
            "SELECT c.conversation_id, COUNT(DISTINCT a.version_id) AS version_count, "
            "MIN(a.version_id) AS version_id FROM conversations c "
            "JOIN messages m ON m.conversation_id=c.conversation_id "
            "JOIN answer_assessments a ON a.message_id=m.message_id "
            "WHERE a.version_id IS NOT NULL GROUP BY c.conversation_id"
        ).fetchall()
        updates = [(row["version_id"], row["conversation_id"]) for row in rows if row["version_count"] == 1]
        if updates:
            conn.executemany("UPDATE conversations SET version_id=? WHERE conversation_id=?", updates)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conversations_proj_ver ON conversations(project_id, version_id)")

    def _configure_wal(self, conn: sqlite3.Connection) -> None:
        """磁盘数据库启用 WAL 日志模式，提升后台写入与界面并发读取的稳定性。"""
        if str(self.db_path) == ":memory:":
            return
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError:
            pass

    @staticmethod
    def _migrate_message_turn_ids(conn: sqlite3.Connection) -> None:
        """为旧库 messages 表原地补齐 turn_id 列与索引；新库由 SCHEMA 直接建好。"""
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
        if not columns:
            return
        if "turn_id" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN turn_id TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_turn ON messages(conversation_id, turn_id)")

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        # 每次连接都开启外键约束和忙等待超时，保证并发安全且无孤儿记录。
        # 使用上下文管理器确保 Windows 下数据库文件及时释放。
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def save_assessment_failures(self, records: list[dict]) -> None:
        """独立提交诊断，不依赖回答是否保存或候选是否仍然存在。"""
        if not records:
            return
        with self.connection() as conn:
            conn.executemany(
                "INSERT INTO assessment_failures VALUES "
                "(:failure_id,:run_id,:version_id,:source,:model,:batch_id,:chunk_id,"
                ":stage,:reason_code,:reason,:exception_type,:http_status,:created_at)", records)

    def list_assessment_failures(self, *, run_id: str | None = None,
                                 version_id: str | None = None) -> list:
        clauses, params = [], []
        for key, value in (("run_id", run_id), ("version_id", version_id)):
            if value is not None:
                clauses.append(f"{key}=?")
                params.append(value)
        with self.connection() as conn:
            return conn.execute("SELECT * FROM assessment_failures" +
                                (" WHERE " + " AND ".join(clauses) if clauses else "") +
                                " ORDER BY created_at, failure_id", params).fetchall()

    def load_model_settings(self) -> dict[str, str]:
        from .model_settings import MODEL_KEYS, SECRET_MODEL_KEYS
        from .secret_store import unprotect_secret
        with self.connection() as conn:
            result = {}
            for row in conn.execute("SELECT key, value FROM settings"):
                key = row["key"]
                if key in MODEL_KEYS:
                    value = row["value"]
                    result[key] = unprotect_secret(value) if key in SECRET_MODEL_KEYS else value
            return result

    def save_model_settings(self, values: dict[str, str]) -> None:
        from .model_settings import MODEL_KEYS, SECRET_MODEL_KEYS
        from .secret_store import protect_secret
        if set(values) - set(MODEL_KEYS):
            raise ValueError("未知的模型配置字段")
        encoded = [
            (key, protect_secret(str(value)) if key in SECRET_MODEL_KEYS else str(value))
            for key, value in values.items()
        ]
        with self.connection() as conn:
            conn.executemany(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                encoded,
            )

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

    @staticmethod
    def _chunk_filter_sql(version_id: str, keyword: str = "") -> tuple[str, list[str]]:
        where = "f.version_id=?"
        params: list[str] = [version_id]
        value = keyword.strip()
        if value:
            like = f"%{value}%"
            where += " AND (f.relative_path LIKE ? OR f.language LIKE ? OR c.node_type LIKE ? OR COALESCE(c.symbol_name,'') LIKE ? OR c.parse_mode LIKE ?)"
            params.extend([like] * 5)
        return where, params

    def count_chunks(self, version_id: str, keyword: str = "") -> int:
        where, params = self._chunk_filter_sql(version_id, keyword)
        with self.connection() as conn:
            return int(conn.execute(f"SELECT COUNT(*) FROM code_chunks c JOIN files f ON f.file_id=c.file_id WHERE {where}", params).fetchone()[0])

    def list_chunks_page(self, version_id: str, offset: int, limit: int,
                         keyword: str = "", sort_key: str = "relative_path",
                         descending: bool = False):
        sort_columns = {
            "relative_path": "f.relative_path", "language": "f.language",
            "node_type": "c.node_type", "symbol_name": "c.symbol_name",
            "start_line": "c.start_line", "end_line": "c.end_line",
            "parse_mode": "c.parse_mode",
        }
        order = sort_columns.get(sort_key, sort_columns["relative_path"])
        direction = "DESC" if descending else "ASC"
        where, params = self._chunk_filter_sql(version_id, keyword)
        params.extend([max(0, int(limit)), max(0, int(offset))])
        with self.connection() as conn:
            return conn.execute(
                f"SELECT c.*, f.relative_path, f.absolute_path, f.language "
                f"FROM code_chunks c JOIN files f ON f.file_id=c.file_id WHERE {where} "
                f"ORDER BY {order} {direction}, c.chunk_id ASC LIMIT ? OFFSET ?", params
            ).fetchall()

    def find_cached_embeddings(self, cache_keys: list[str], batch_size: int = 400) -> dict[str, sqlite3.Row]:
        if not cache_keys:
            return {}
        found: dict[str, sqlite3.Row] = {}
        with self.connection() as conn:
            for start in range(0, len(cache_keys), batch_size):
                keys = cache_keys[start:start + batch_size]
                placeholders = ",".join("?" for _ in keys)
                rows = conn.execute(f"SELECT * FROM embedding_cache WHERE cache_key IN ({placeholders})", keys).fetchall()
                found.update({row["cache_key"]: row for row in rows})
        return found

    def save_embedding_cache_batch(self, records: Iterable[tuple[str, str, str, int, int, bytes, int]]) -> None:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.executemany(
                "INSERT INTO embedding_cache (cache_key, embedding_input_hash, model, dimensions, text_version, vector_data, vector_length, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(embedding_input_hash, model, dimensions, text_version) DO UPDATE SET "
                "cache_key=excluded.cache_key, vector_data=excluded.vector_data, vector_length=excluded.vector_length, created_at=excluded.created_at",
                [(key, input_hash, model, dimensions, text_version, data, length, now)
                 for key, input_hash, model, dimensions, text_version, data, length in records],
            )



    def create_vector_index(self, index_id: str, version_id: str, model: str, dimensions: int, index_path: str, chunk_count: int, status: str) -> None:
        """保存当前版本的向量索引元数据。"""
        from datetime import datetime, timezone
        with self.connection() as conn:
            conn.execute("DELETE FROM vector_indexes WHERE version_id=? AND model=? AND dimensions=?", (version_id, model, dimensions))
            conn.execute(
                "INSERT INTO vector_indexes (index_id, version_id, model, dimensions, index_path, "
                "chunk_count, status, error_message, created_at, text_version) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
                (index_id, version_id, model, dimensions, index_path, chunk_count, status,
                 datetime.now(timezone.utc).isoformat(), EMBEDDING_TEXT_VERSION),
            )

    def save_embeddings(self, index_id: str, rows: Iterable[tuple[str, str, int, int]]) -> None:
        """保存 FAISS 行号到代码块的映射。"""
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.executemany("INSERT INTO embeddings VALUES (?, ?, ?, ?, ?, ?, ?)", [(str(__import__('uuid').uuid4()), index_id, chunk_id, chunk_hash, vector_row, dimensions, now) for chunk_id, chunk_hash, vector_row, dimensions in rows])

    def publish_vector_index(self, index_id, version_id, model, dimensions, index_path, embeddings):
        from datetime import datetime, timezone
        from uuid import uuid4
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.execute("DELETE FROM vector_indexes WHERE version_id=? AND model=? AND dimensions=?", (version_id, model, dimensions))
            conn.execute(
                "INSERT INTO vector_indexes (index_id, version_id, model, dimensions, index_path, chunk_count, status, created_at, text_version) "
                "VALUES (?, ?, ?, ?, ?, ?, 'ready', ?, ?)",
                (index_id, version_id, model, dimensions, index_path, len(embeddings), now, EMBEDDING_TEXT_VERSION),
            )
            conn.executemany("INSERT INTO embeddings VALUES (?, ?, ?, ?, ?, ?, ?)", [
                (str(uuid4()), index_id, item.chunk_id, item.chunk_hash, row, dimensions, now)
                for row, item in enumerate(embeddings)
            ])

    def publish_vector_index_rows(self, index_id, version_id, model, dimensions,
                                  index_path, chunk_count, rows):
        from datetime import datetime, timezone
        from uuid import uuid4
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.execute("DELETE FROM vector_indexes WHERE version_id=? AND model=? AND dimensions=?", (version_id, model, dimensions))
            conn.execute(
                "INSERT INTO vector_indexes (index_id, version_id, model, dimensions, index_path, chunk_count, status, created_at, text_version) "
                "VALUES (?, ?, ?, ?, ?, ?, 'ready', ?, ?)",
                (index_id, version_id, model, dimensions, index_path, chunk_count, now, EMBEDDING_TEXT_VERSION),
            )
            conn.executemany("INSERT INTO embeddings VALUES (?, ?, ?, ?, ?, ?, ?)", [
                (str(uuid4()), index_id, chunk_id, chunk_hash, vector_row, dimensions, now)
                for vector_row, (chunk_id, chunk_hash) in enumerate(rows)
            ])

    def mark_vector_index(self, index_id: str, status: str, error_message: str | None) -> None:
        with self.connection() as conn:
            conn.execute("UPDATE vector_indexes SET status=?, error_message=? WHERE index_id=?", (status, error_message, index_id))

    def find_ready_vector_index(self, version_id: str, model: str = "text-embedding-v4", dimensions: int = 1024):
        with self.connection() as conn:
            return conn.execute("SELECT * FROM vector_indexes WHERE version_id=? AND model=? AND dimensions=? AND status='ready' AND text_version=? ORDER BY created_at DESC LIMIT 1", (version_id, model, dimensions, EMBEDDING_TEXT_VERSION)).fetchone()

    def find_outdated_vector_index(self, version_id: str, model: str, dimensions: int):
        with self.connection() as conn:
            return conn.execute(
                "SELECT * FROM vector_indexes WHERE version_id=? AND model=? AND dimensions=? "
                "AND text_version<>? LIMIT 1", (version_id, model, dimensions, EMBEDDING_TEXT_VERSION),
            ).fetchone()

    def embedding_by_row(self, index_id: str, vector_row: int):
        with self.connection() as conn:
            return conn.execute("SELECT * FROM embeddings WHERE index_id=? AND vector_row=?", (index_id, vector_row)).fetchone()

    def embeddings_by_rows(self, index_id: str, vector_rows: Iterable[int], batch_size: int = 400) -> dict[int, sqlite3.Row]:
        """单连接批量查回向量行号对应的代码块映射，避免逐行 N+1 建连。"""
        unique_rows = list(dict.fromkeys(int(row) for row in vector_rows))
        if not unique_rows:
            return {}
        found: dict[int, sqlite3.Row] = {}
        with self.connection() as conn:
            for start in range(0, len(unique_rows), batch_size):
                batch = unique_rows[start:start + batch_size]
                placeholders = ",".join("?" for _ in batch)
                rows = conn.execute(
                    f"SELECT * FROM embeddings WHERE index_id=? AND vector_row IN ({placeholders})",
                    [index_id, *batch],
                ).fetchall()
                for row in rows:
                    found[int(row["vector_row"])] = row
        return found

    def update_vector_index_path(self, index_id: str, path: str) -> None:
        with self.connection() as conn:
            conn.execute("UPDATE vector_indexes SET index_path=? WHERE index_id=?", (path, index_id))

    def list_embedding_rows(self, index_id: str):
        with self.connection() as conn:
            return conn.execute("SELECT vector_row, chunk_id, chunk_hash FROM embeddings "
                                "WHERE index_id=? ORDER BY vector_row", (index_id,)).fetchall()


    def list_chunks_by_ids(self, version_id: str, chunk_ids: list[str]):
        """按检索结果顺序之外的安全集合查询代码块详情。"""
        if not chunk_ids:
            return []
        placeholders = ",".join("?" for _ in chunk_ids)
        params = [version_id, *chunk_ids]
        with self.connection() as conn:
            rows = conn.execute(f"SELECT c.*, f.relative_path, f.absolute_path, f.language FROM code_chunks c JOIN files f ON f.file_id=c.file_id WHERE f.version_id=? AND c.chunk_id IN ({placeholders})", params).fetchall()
        order = {chunk_id: index for index, chunk_id in enumerate(chunk_ids)}
        return sorted(rows, key=lambda row: order.get(row["chunk_id"], len(order)))

    def find_chunks_by_symbols(self, version_id: str, symbols: list[str], limit: int = 12):
        """只在当前项目版本按符号精确匹配，避免扫描全部源码。"""
        values = [item for item in symbols if item and len(item) >= 2][:12]
        if not values:
            return []
        placeholders = ",".join("?" for _ in values)
        with self.connection() as conn:
            return conn.execute(
                f"SELECT c.*, f.relative_path, f.absolute_path, f.language FROM code_chunks c "
                f"JOIN files f ON f.file_id=c.file_id WHERE f.version_id=? "
                f"AND c.symbol_name COLLATE NOCASE IN ({placeholders}) LIMIT ?",
                [version_id, *values, limit],
            ).fetchall()

    def find_chunks_by_paths(self, version_id: str, hints: list[str], limit: int = 8):
        values = [item.replace("\\", "/").split("/")[-1] for item in hints if item][:5]
        if not values:
            return []
        where = " OR ".join("f.relative_path LIKE ?" for _ in values)
        with self.connection() as conn:
            return conn.execute(
                "SELECT c.*, f.relative_path, f.absolute_path, f.language FROM code_chunks c "
                f"JOIN files f ON f.file_id=c.file_id WHERE f.version_id=? AND ({where}) LIMIT ?",
                [version_id, *(f"%{item}%" for item in values), limit],
            ).fetchall()

    def related_chunk_ids(self, version_id: str, chunk_id: str, limit: int = 12) -> list[str]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT CASE WHEN source_chunk_id=? THEN target_chunk_id ELSE source_chunk_id END AS neighbor "
                "FROM symbol_relations WHERE version_id=? AND "
                "((source_chunk_id=? AND target_chunk_id IS NOT NULL) OR target_chunk_id=?) "
                "ORDER BY confidence DESC LIMIT ?",
                (chunk_id, version_id, chunk_id, chunk_id, max(0, limit)),
            ).fetchall()
        return [row[0] for row in rows]

    def save_symbol_relations(self, version_id: str, records: list[tuple]) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM symbol_relations WHERE version_id=?", (version_id,))
            conn.executemany(
                "INSERT INTO symbol_relations VALUES (?, ?, ?, ?, ?, ?, ?, ?)", records,
            )


    def project_id_for_version(self, version_id: str) -> str:
        """返回版本所属项目，用于隔离不同项目的本地索引目录。"""
        with self.connection() as conn:
            row = conn.execute("SELECT project_id FROM project_versions WHERE version_id=?", (version_id,)).fetchone()
        if not row:
            raise ValueError("找不到项目版本")
        return str(row["project_id"])

    def version_details(self, version_id: str):
        """返回带项目名称的版本记录，供版本切换和问答记录使用。"""
        with self.connection() as conn:
            return conn.execute(
                "SELECT pv.*, p.name AS project_name FROM project_versions pv "
                "JOIN projects p ON p.project_id=pv.project_id WHERE pv.version_id=?",
                (version_id,),
            ).fetchone()

    def record_project_opened(self, project_id: str, version_id: str, opened_at: str) -> None:
        with self.connection() as conn:
            if conn.execute("SELECT 1 FROM project_versions WHERE project_id=? AND version_id=? AND status='ready'",
                            (project_id, version_id)).fetchone() is None:
                raise ValueError("找不到可用的项目版本")
            conn.execute("INSERT INTO project_history(project_id,last_opened_at,hidden) VALUES (?,?,0) "
                         "ON CONFLICT(project_id) DO UPDATE SET last_opened_at=excluded.last_opened_at, hidden=0",
                         (project_id, opened_at))
            conn.execute("UPDATE projects SET current_version_id=? WHERE project_id=?", (version_id, project_id))
            conn.execute("INSERT INTO settings(key,value) VALUES ('session/last_version_id',?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (version_id,))

    def clear_last_opened_version(self) -> None:
        """显式关闭项目后停止启动恢复，不删除历史或项目数据。"""
        with self.connection() as conn:
            conn.execute("INSERT INTO settings(key,value) VALUES ('session/last_version_id','') "
                         "ON CONFLICT(key) DO UPDATE SET value=''")

    def last_opened_version(self):
        """恢复准确的成功打开版本，不自动改选其他版本。"""
        with self.connection() as conn:
            saved = conn.execute("SELECT value FROM settings WHERE key='session/last_version_id'").fetchone()
            if saved is not None:
                version_id = saved["value"]
            else:
                # 兼容已有历史数据；未知打开时间的旧导入项目不自动恢复。
                row = conn.execute(
                    "SELECT p.current_version_id FROM projects p JOIN project_history h USING(project_id) "
                    "WHERE h.hidden=0 AND h.last_opened_at IS NOT NULL ORDER BY h.last_opened_at DESC LIMIT 1"
                ).fetchone()
                version_id = row["current_version_id"] if row else None
        return self.version_details(version_id) if version_id else None

    def remove_project_history(self, project_id: str) -> None:
        """只隐藏历史记录，保留项目、版本、索引及磁盘文件。"""
        with self.connection() as conn:
            conn.execute("UPDATE project_history SET hidden=1 WHERE project_id=?", (project_id,))
            conn.execute("UPDATE settings SET value='' WHERE key='session/last_version_id' AND value IN "
                         "(SELECT version_id FROM project_versions WHERE project_id=?)", (project_id,))

    def list_project_history(self) -> list[dict]:
        from app.projects.project_availability import project_availability
        with self.connection() as conn:
            projects = conn.execute(
                "SELECT p.*, h.last_opened_at FROM projects p JOIN project_history h USING(project_id) "
                "WHERE h.hidden=0 ORDER BY h.last_opened_at DESC, p.updated_at DESC, p.project_id"
            ).fetchall()
            versions = conn.execute("SELECT * FROM project_versions WHERE status='ready' ORDER BY version_number DESC").fetchall()
        by_project = {}
        for version in versions:
            by_project.setdefault(version["project_id"], []).append(version)
        result = []
        for project in projects:
            candidates = by_project.get(project["project_id"], [])
            candidates = sorted(candidates, key=lambda v: v["version_id"] != project["current_version_id"])
            checked = [(v, project_availability(v)) for v in candidates]
            available = next((v for v, state in checked if state["available"]), None)
            state = next((state for v, state in checked if v is available),
                         checked[0][1] if checked else project_availability(None))
            result.append({**dict(project), "version_id": available["version_id"] if available else None,
                           **state})
        return result

    def project_history_empty_message(self) -> str:
        with self.connection() as conn:
            has_projects = conn.execute("SELECT 1 FROM projects LIMIT 1").fetchone() is not None
        if not has_projects:
            return "首次使用，尚未导入项目。请通过“项目 → 打开项目目录”或“导入 ZIP 项目”开始。"
        return "项目历史为空，历史记录可能已被移除。原始文件未被删除，可通过“项目”菜单重新导入目录或 ZIP。"

    def list_versions(self, project_id: str):
        with self.connection() as conn:
            return conn.execute(
                "SELECT * FROM project_versions WHERE project_id=? "
                "ORDER BY version_number DESC",
                (project_id,),
            ).fetchall()

    def list_failed_files(self, version_id: str):
        with self.connection() as conn:
            return conn.execute(
                "SELECT relative_path, error_message FROM files "
                "WHERE version_id=? AND parse_status='failed' ORDER BY relative_path",
                (version_id,),
            ).fetchall()

    def version_counts(self, version_id: str) -> tuple[int, int, int]:
        """返回已有版本的文件、代码块和失败文件数量。"""
        with self.connection() as conn:
            files = int(conn.execute("SELECT COUNT(*) AS n FROM files WHERE version_id=?", (version_id,)).fetchone()["n"])
            chunks = int(conn.execute("SELECT COUNT(*) AS n FROM code_chunks c JOIN files f ON f.file_id=c.file_id WHERE f.version_id=?", (version_id,)).fetchone()["n"])
            failed = int(conn.execute("SELECT COUNT(*) AS n FROM files WHERE version_id=? AND parse_status='failed'", (version_id,)).fetchone()["n"])
        return files, chunks, failed

    def create_conversation(self, conversation_id: str, project_id: str, created_at: str,
                            version_id: str | None = None) -> None:
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO conversations (conversation_id, project_id, version_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (conversation_id, project_id, version_id, created_at, created_at),
            )

    def save_message(self, message_id: str, conversation_id: str, role: str, content: str, created_at: str) -> None:
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO messages (message_id, conversation_id, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
                (message_id, conversation_id, role, content, created_at),
            )

    def save_evidences(self, evidences: Iterable[tuple[str, str, str, str]]) -> None:
        """保存 answer message 对应的 (evidence_id, message_id, chunk_id, label)。"""
        rows = list(evidences)
        if not rows:
            return
        with self.connection() as conn:
            conn.executemany(
                "INSERT INTO evidences (evidence_id, message_id, chunk_id, label) VALUES (?, ?, ?, ?)",
                rows,
            )

    def save_evidence_score(self, score_id: str, message_id: str, score: float, level: str, reason: str) -> None:
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO evidence_scores (score_id, message_id, score, level, reason) VALUES (?, ?, ?, ?, ?)",
                (score_id, message_id, score, level, reason),
            )

    def save_completed_answer(self, conversation_id: str, project_id: str, question: str,
                              answer: str, evidence: list[dict], score: float | None,
                              level: str, reason: str, created_at: str,
                              assessment: dict | None = None, version_id: str | None = None,
                              question_message_id: str | None = None) -> str:
        """完整回答、问题和证据原子保存，任何一项失败都回滚。"""
        from uuid import uuid4
        if not answer.strip():
            raise ValueError("不能保存空回答")
        # 会话必须绑定到回答所依据的版本；调用方未显式给出时沿用评估记录中的版本。
        version_id = version_id or (assessment or {}).get("version_id")
        answer_id = str(uuid4())
        turn_id = str(uuid4())
        with self.connection() as conn:
            # 已存在的会话只刷新活跃时间，不改写它已有的项目和版本归属。
            conn.execute(
                "INSERT INTO conversations (conversation_id, project_id, version_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(conversation_id) DO UPDATE SET updated_at=excluded.updated_at",
                (conversation_id, project_id, version_id, created_at, created_at))
            conn.executemany(
                "INSERT INTO messages (message_id, conversation_id, role, content, created_at, turn_id) "
                "VALUES (?, ?, ?, ?, ?, ?)", [
                (question_message_id or str(uuid4()), conversation_id, "user", question, created_at, turn_id),
                (answer_id, conversation_id, "assistant", answer, created_at, turn_id),
            ])
            conn.executemany("INSERT INTO evidences VALUES (?, ?, ?, ?)", [
                (str(uuid4()), answer_id, item["chunk_id"],
                 f"[{item['number']}] {item['path']}:{item['start_line']}-{item['end_line']}")
                for item in evidence
            ])
            conn.execute("INSERT INTO evidence_scores VALUES (?, ?, ?, ?, ?)",
                         (str(uuid4()), answer_id, score, level, reason))
            if assessment is not None:
                reliability = assessment.get("reliability") or {}
                conn.execute("INSERT INTO answer_assessments VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                    answer_id, assessment.get("version_id"), "reliability-v1",
                    assessment.get("score_mode", "unverified"), reliability.get("score"),
                    "不适用" if assessment.get("score_mode") == "no_code_evidence" else reliability.get("level", "待核验"), json.dumps({
                        "query_plan": assessment.get("query_plan", {}),
                        "retrieval_stats": assessment.get("retrieval_stats", {}),
                        "assessment_stats": assessment.get("assessment_stats", {}),
                        "chat_metrics": assessment.get("chat_metrics"),
                        "reliability": reliability, "mode": assessment.get("mode", "standard"),
                    }, ensure_ascii=False), created_at))
                aspects = {item["aspect_id"]: item for item in assessment.get("query_plan", {}).get("aspects", [])}
                statuses = {item["aspect_id"]: item for item in reliability.get("aspects", [])}
                conn.executemany("INSERT INTO answer_aspects VALUES (?, ?, ?, ?, ?, ?)", [
                    (answer_id, key, item["text"], item["weight"],
                     statuses.get(key, {}).get("status", "not_verifiable"),
                     statuses.get(key, {}).get("missing_reason", ""))
                    for key, item in aspects.items()])
                analyses = assessment.get("analyses", {})
                conn.executemany("INSERT INTO evidence_assessments VALUES (?, ?, ?, ?, ?)", [
                    (answer_id, item["chunk_id"], analyses[item["chunk_id"]].get("evidence_role", "context"),
                     analyses[item["chunk_id"]]["evidence_score"],
                     json.dumps(analyses[item["chunk_id"]], ensure_ascii=False))
                    for item in evidence if item["chunk_id"] in analyses])
        return answer_id

    # 会话列表的统一投影：包含活跃时间、消息数和首条提问摘要，供历史入口展示。
    CONVERSATION_SUMMARY = (
        "SELECT c.conversation_id, c.project_id, c.version_id, c.created_at, "
        "COALESCE(c.updated_at, c.created_at) AS updated_at, "
        "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.conversation_id) AS message_count, "
        "(SELECT m.content FROM messages m WHERE m.conversation_id=c.conversation_id AND m.role='user' "
        "ORDER BY m.created_at, m.rowid LIMIT 1) AS preview "
        "FROM conversations c "
    )

    def list_conversations(self, project_id: str, version_id: str) -> list[dict]:
        """列出某个项目指定版本下的会话，最近使用的排在最前。"""
        with self.connection() as conn:
            rows = conn.execute(
                self.CONVERSATION_SUMMARY + "WHERE c.project_id=? AND c.version_id=? "
                "ORDER BY updated_at DESC, c.rowid DESC",
                (project_id, version_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_unlinked_conversations(self, project_id: str) -> list[dict]:
        """列出没有版本归属的旧会话：无法确定版本，只作为历史参考，不参与版本隔离。"""
        with self.connection() as conn:
            rows = conn.execute(
                self.CONVERSATION_SUMMARY + "WHERE c.project_id=? AND c.version_id IS NULL "
                "ORDER BY updated_at DESC, c.rowid DESC",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def latest_conversation(self, project_id: str, version_id: str) -> dict | None:
        conversations = self.list_conversations(project_id, version_id)
        return conversations[0] if conversations else None

    def conversation_transcript(self, conversation_id: str) -> list[dict]:
        """按保存顺序返回会话消息，AI 消息附带引用证据与可靠度。

        同一轮问答的问题和回答共用时间戳，用 rowid 兜底保证提问在前、回答在后。
        证据按 chunk_id 关联回原代码块；版本被删除后关联失效，此处保留记录并标记
        为不可定位，由界面给出提示，而不是丢弃这条历史引用。
        """
        with self.connection() as conn:
            messages = conn.execute(
                "SELECT message_id, role, content, created_at FROM messages WHERE conversation_id=? "
                "ORDER BY created_at, rowid",
                (conversation_id,),
            ).fetchall()
            evidences = conn.execute(
                "SELECT e.message_id, e.chunk_id, e.label, c.start_line, c.end_line, c.symbol_name, "
                "f.relative_path, f.absolute_path FROM evidences e "
                "LEFT JOIN code_chunks c ON c.chunk_id=e.chunk_id "
                "LEFT JOIN files f ON f.file_id=c.file_id "
                "WHERE e.message_id IN (SELECT message_id FROM messages WHERE conversation_id=?) "
                "ORDER BY e.rowid",
                (conversation_id,),
            ).fetchall()
            scores = {row["message_id"]: row for row in conn.execute(
                "SELECT message_id, score, level, reason FROM evidence_scores "
                "WHERE message_id IN (SELECT message_id FROM messages WHERE conversation_id=?)",
                (conversation_id,),
            ).fetchall()}
            answer_details = {}
            for row in conn.execute(
                "SELECT a.message_id, a.score_mode, a.reliability_score, a.reliability_level, a.details_json "
                "FROM answer_assessments a JOIN messages m ON m.message_id=a.message_id "
                "WHERE m.conversation_id=? AND m.role='assistant'", (conversation_id,),
            ):
                try:
                    details = json.loads(row["details_json"])
                except (TypeError, ValueError):
                    details = {}
                if not isinstance(details, dict):
                    details = {}
                answer_details[row["message_id"]] = {
                    "score_mode": row["score_mode"],
                    "level": row["reliability_level"],
                    "score": row["reliability_score"],
                    "retrieval_stats": details.get("retrieval_stats"),
                    "assessment_stats": details.get("assessment_stats"),
                    "chat_metrics": details.get("chat_metrics"),
                }
            # 评估角色与支持度单独存放，回放时一并还原，历史证据分类与实时回答一致。
            assessments = {(row["message_id"], row["chunk_id"]): row for row in conn.execute(
                "SELECT message_id, chunk_id, role, support_score FROM evidence_assessments "
                "WHERE message_id IN (SELECT message_id FROM messages WHERE conversation_id=?)",
                (conversation_id,),
            ).fetchall()}
        grouped: dict[str, list[dict]] = {}
        for row in evidences:
            assessment = assessments.get((row["message_id"], row["chunk_id"]))
            grouped.setdefault(row["message_id"], []).append({
                "chunk_id": row["chunk_id"], "label": row["label"],
                "path": row["relative_path"] or "", "absolute_path": row["absolute_path"] or "",
                "symbol": row["symbol_name"] or "", "start_line": row["start_line"],
                "end_line": row["end_line"], "available": row["relative_path"] is not None,
                "role": assessment["role"] if assessment else None,
                "support_score": assessment["support_score"] if assessment else None,
            })
        return [
            {**dict(message), "evidences": grouped.get(message["message_id"], []),
             "score": dict(scores[message["message_id"]]) if message["message_id"] in scores else None,
             "answer_details": answer_details.get(message["message_id"])}
            for message in messages
        ]

    def conversation_owner(self, conversation_id: str) -> dict | None:
        """返回会话所属项目和版本；会话不存在时返回 None。"""
        with self.connection() as conn:
            row = conn.execute(
                "SELECT project_id, version_id FROM conversations WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
        return dict(row) if row else None

    def delete_conversation(self, conversation_id: str, project_id: str | None = None,
                            version_id: str | None = None) -> dict[str, int]:
        """按会话删除问答数据，返回各表实际删除行数。

        删除范围严格限制在这条会话自己的消息链上：conversations → messages →
        evidences / evidence_scores / answer_assessments / answer_aspects /
        evidence_assessments。部分旧库的表没有级联外键，因此逐表显式删除；
        所有语句在同一个事务里执行，任何一步失败都会回滚，界面不会出现
        “显示已清空、数据仍在”的状态。

        ``assessment_failures`` 只按 run_id / version_id / chunk_id 记录模型评估
        诊断，与会话和消息没有关联。按版本删除会连带删掉同一版本其他会话仍在
        使用的诊断记录，因此这里不删除它。

        传入 project_id / version_id 时先校验归属，避免当前会话指向别的项目或
        版本时误删其他历史。
        """
        counts = {table: 0 for table in (
            "conversations", "messages", "evidences", "evidence_scores",
            "answer_assessments", "answer_aspects", "evidence_assessments")}
        with self.connection() as conn:
            row = conn.execute(
                "SELECT project_id, version_id FROM conversations WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
            if row is None:
                return counts
            if project_id is not None and row["project_id"] != project_id:
                raise ValueError("会话不属于当前项目，拒绝删除")
            if version_id is not None and row["version_id"] != version_id:
                raise ValueError("会话不属于当前版本，拒绝删除")
            message_scope = "message_id IN (SELECT message_id FROM messages WHERE conversation_id=?)"
            for table in ("evidences", "evidence_scores", "answer_assessments",
                          "answer_aspects", "evidence_assessments"):
                counts[table] = conn.execute(
                    f"DELETE FROM {table} WHERE {message_scope}", (conversation_id,)).rowcount
            counts["messages"] = conn.execute(
                "DELETE FROM messages WHERE conversation_id=?", (conversation_id,)).rowcount
            counts["conversations"] = conn.execute(
                "DELETE FROM conversations WHERE conversation_id=?", (conversation_id,)).rowcount
        return counts

    def delete_question_turn(self, conversation_id: str, project_id: str, version_id: str,
                             question_id: str) -> bool:
        """Delete one verified question/answer pair. Return whether the session is empty."""
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            owner = conn.execute(
                "SELECT project_id, version_id FROM conversations WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
            if owner is None or (owner["project_id"], owner["version_id"]) != (project_id, version_id):
                raise ValueError("会话不属于当前项目版本")
            question = conn.execute(
                "SELECT created_at, turn_id FROM messages WHERE conversation_id=? AND message_id=? AND role='user'",
                (conversation_id, question_id),
            ).fetchone()
            if question is None:
                raise ValueError("找不到要删除的已保存提问")
            if question["turn_id"]:
                pair = conn.execute(
                    "SELECT message_id, role FROM messages WHERE conversation_id=? AND turn_id=? ORDER BY rowid",
                    (conversation_id, question["turn_id"]),
                ).fetchall()
            else:
                # 兼容旧库中没有 turn_id 的历史记录，沿用同时间戳配对逻辑。
                pair = conn.execute(
                    "SELECT message_id, role FROM messages WHERE conversation_id=? AND created_at=? ORDER BY rowid",
                    (conversation_id, question["created_at"]),
                ).fetchall()
            if (len(pair) != 2 or pair[0]["message_id"] != question_id
                    or pair[1]["role"] != "assistant"):
                raise ValueError("无法安全识别这条历史提问对应的回答")
            ids = (question_id, pair[1]["message_id"])
            for table in ("evidences", "evidence_scores", "answer_assessments", "answer_aspects",
                          "evidence_assessments"):
                conn.execute(f"DELETE FROM {table} WHERE message_id IN (?, ?)", ids)
            conn.execute("DELETE FROM messages WHERE message_id IN (?, ?)", ids)
            latest = conn.execute(
                "SELECT MAX(created_at) FROM messages WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()[0]
            if latest is None:
                conn.execute("DELETE FROM conversations WHERE conversation_id=?", (conversation_id,))
                return True
            conn.execute("UPDATE conversations SET updated_at=? WHERE conversation_id=?",
                         (latest, conversation_id))
            return False

    def get_answer_assessment(self, message_id: str):
        with self.connection() as conn:
            return conn.execute("SELECT * FROM answer_assessments WHERE message_id=?", (message_id,)).fetchone()

    def get_runtime_profile(self, connection_hash: str, model: str):
        with self.connection() as conn:
            return conn.execute("SELECT * FROM model_runtime_profiles WHERE connection_hash=? AND model=?",
                                (connection_hash, model)).fetchone()

    def update_runtime_profile(self, connection_hash: str, model: str, budget: int,
                               overflow: bool, now: str) -> None:
        with self.connection() as conn:
            conn.execute("INSERT INTO model_runtime_profiles VALUES (?, ?, ?, ?, ?) "
                         "ON CONFLICT(connection_hash, model) DO UPDATE SET "
                         "successful_batch_budget=excluded.successful_batch_budget, "
                         "last_overflow_at=CASE WHEN ? THEN excluded.last_overflow_at ELSE model_runtime_profiles.last_overflow_at END, "
                         "last_success_at=CASE WHEN ? THEN model_runtime_profiles.last_success_at ELSE excluded.last_success_at END",
                         (connection_hash, model, budget, now if overflow else None,
                          None if overflow else now, overflow, overflow))
