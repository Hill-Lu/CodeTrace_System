-- CodeTrace System SQLite 数据库初始化脚本
-- 数据库文件默认位置：%LOCALAPPDATA%\CodeTrace_System\data\codetrace_system.sqlite3
PRAGMA foreign_keys = ON;
-- Runtime registers schema baseline 1 after validating legacy tables.
PRAGMA user_version = 1;

CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('directory', 'zip')),
    source_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    current_version_id TEXT
);

CREATE TABLE IF NOT EXISTS project_versions (
    version_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    version_number INTEGER NOT NULL,
    source_type TEXT NOT NULL,
    source_path TEXT NOT NULL,
    workspace_path TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('scanning', 'ready', 'failed')),
    error_message TEXT,
    imported_at TEXT NOT NULL,
    UNIQUE(project_id, content_hash),
    FOREIGN KEY(project_id) REFERENCES projects(project_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS project_history (
 project_id TEXT PRIMARY KEY, last_opened_at TEXT, hidden INTEGER NOT NULL DEFAULT 0 CHECK(hidden IN (0,1)),
 FOREIGN KEY(project_id) REFERENCES projects(project_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS files (
    file_id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    absolute_path TEXT NOT NULL,
    language TEXT NOT NULL,
    extension TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    encoding TEXT NOT NULL DEFAULT 'utf-8',
    parse_status TEXT NOT NULL,
    error_message TEXT,
    UNIQUE(version_id, relative_path),
    FOREIGN KEY(version_id) REFERENCES project_versions(version_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS code_chunks (
    chunk_id TEXT PRIMARY KEY,
    file_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    node_type TEXT NOT NULL,
    symbol_name TEXT,
    parent_symbol TEXT,
    start_line INTEGER NOT NULL CHECK(start_line >= 1),
    end_line INTEGER NOT NULL CHECK(end_line >= start_line),
    start_column INTEGER NOT NULL DEFAULT 0,
    end_column INTEGER NOT NULL DEFAULT 0,
    content TEXT NOT NULL,
    chunk_hash TEXT NOT NULL,
    parse_mode TEXT NOT NULL CHECK(parse_mode IN ('结构化分块', '固定行分块')),
    created_at TEXT NOT NULL,
    UNIQUE(file_id, chunk_index),
    FOREIGN KEY(file_id) REFERENCES files(file_id) ON DELETE CASCADE
);

-- 问答消息、引用证据与证据评分
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id TEXT PRIMARY KEY,
    project_id TEXT,
    version_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
-- turn_id 标识同一轮提问与回答，历史库由运行时迁移补列。
CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    conversation_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    turn_id TEXT
);
CREATE TABLE IF NOT EXISTS evidences (
    evidence_id TEXT PRIMARY KEY,
    message_id TEXT,
    chunk_id TEXT NOT NULL,
    label TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence_scores (
    score_id TEXT PRIMARY KEY,
    message_id TEXT,
    score REAL,
    level TEXT,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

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

-- 可跨版本、跨应用启动复用的 Embedding 缓存。
-- 缓存键由完整 Embedding 输入、模型、维度和文本版本共同确定，
-- 不关联 chunk_id，避免项目版本删除时级联清除可复用向量。
CREATE TABLE IF NOT EXISTS embedding_cache (
 cache_key TEXT PRIMARY KEY, embedding_input_hash TEXT NOT NULL, model TEXT NOT NULL,
 dimensions INTEGER NOT NULL, text_version INTEGER NOT NULL, vector_data BLOB NOT NULL,
 vector_length INTEGER NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(embedding_input_hash, model, dimensions, text_version)
);

-- 语法树符号关系与可解释问答评估；老数据保留，新增表幂等建立。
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
CREATE INDEX IF NOT EXISTS idx_embedding_cache_lookup
 ON embedding_cache(embedding_input_hash, model, dimensions, text_version);
CREATE INDEX IF NOT EXISTS idx_embeddings_row ON embeddings(index_id, vector_row);
CREATE INDEX IF NOT EXISTS idx_messages_conv_created ON messages(conversation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_turn ON messages(conversation_id, turn_id);
CREATE INDEX IF NOT EXISTS idx_conversations_proj_ver ON conversations(project_id, version_id);
CREATE INDEX IF NOT EXISTS idx_evidences_message ON evidences(message_id);
