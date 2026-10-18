from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


# 0 表示旧版索引：数据库代码块的源码可能未进入向量化输入。
EMBEDDING_TEXT_VERSION = 1

# 数据库、检索逻辑和界面共用的分块方式，避免暴露内部英文缩写。
STRUCTURED_CHUNK_MODE = "结构化分块"
FIXED_LINE_CHUNK_MODE = "固定行分块"


@dataclass
class FileRecord:
    """版本中的单个源文件及其扫描、解析状态。"""
    file_id: str
    version_id: str
    relative_path: str
    absolute_path: str
    language: str
    extension: str
    size_bytes: int
    sha256: str
    encoding: str = "utf-8"
    parse_status: str = "parsed"
    error_message: str | None = None
    content: str | None = field(default=None, repr=False, compare=False)


@dataclass
class CodeChunk:
    """按语法结构或固定行数切分得到的代码块。"""
    chunk_id: str
    file_id: str
    relative_path: str
    language: str
    chunk_index: int
    node_type: str
    symbol_name: str | None
    parent_symbol: str | None
    start_line: int
    end_line: int
    start_column: int
    end_column: int
    content: str
    chunk_hash: str
    parse_mode: str
    created_at: str


@dataclass
class ProjectVersion:
    """一次目录或 ZIP 导入生成的不可变项目版本。"""
    version_id: str
    project_id: str
    project_name: str
    version_number: int
    source_type: str
    source_path: str
    workspace_path: str
    content_hash: str
    status: str
    imported_at: str
    file_count: int = 0
    chunk_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    errors: list[str] = field(default_factory=list)
    reused: bool = False

    @property
    def root(self) -> Path:
        """返回该版本对应的可读取工作区目录。"""
        return Path(self.workspace_path)


@dataclass
class EmbeddingResult:
    """一个代码块对应的向量及其版本校验信息。"""
    chunk_id: str
    chunk_hash: str
    vector: list[float]
    model: str
    dimensions: int


@dataclass
class VectorIndex:
    """当前项目版本的本地向量索引记录。"""
    index_id: str
    version_id: str
    model: str
    dimensions: int
    index_path: str
    chunk_count: int
    status: str
    error_message: str | None = None


@dataclass
class SearchResult:
    """一次语义检索命中的代码块及相似度。"""
    chunk_id: str
    score: float
    vector_row: int
