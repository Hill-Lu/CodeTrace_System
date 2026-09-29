"""本地向量索引服务。"""

from __future__ import annotations

import json
import math
from pathlib import Path
from uuid import uuid4

from .models import EmbeddingResult, SearchResult, VectorIndex


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


class VectorService:
    """优先使用 FAISS；FAISS 不可用时使用 JSON 向量文件完成后备检索。"""

    def __init__(self, storage_root: Path, repository) -> None:
        self.storage_root = storage_root
        self.repository = repository

    def _paths(self, project_id: str, version_id: str) -> tuple[Path, Path]:
        folder = self.storage_root / "indexes" / project_id / version_id
        return folder / "index.faiss", folder / "vectors.json"

    def build_index(self, version_id: str, embeddings: list[EmbeddingResult], model: str = "text-embedding-v4", dimensions: int = 1024, token=None) -> VectorIndex:
        existing = self.repository.find_ready_vector_index(version_id, model, dimensions)
        if existing and Path(existing["index_path"]).is_file():
            return VectorIndex(existing["index_id"], existing["version_id"], existing["model"], existing["dimensions"], existing["index_path"], existing["chunk_count"], existing["status"], existing["error_message"])
        if not embeddings:
            raise ValueError("当前版本没有可向量化的代码块")
        if any(len(item.vector) != dimensions for item in embeddings):
            raise ValueError("Embedding 向量维度与配置不一致")
        index_id = str(uuid4())
        faiss_path, json_path = self._paths(self.repository.project_id_for_version(version_id), version_id)
        faiss_path.parent.mkdir(parents=True, exist_ok=True)
        staged_faiss = faiss_path.with_name(f"{index_id}.tmp.faiss")
        staged_json = json_path.with_name(f"{index_id}.tmp.json")
        backup = None
        published = False
        try:
            if token:
                token.check()
            normalized = [_normalize(item.vector) for item in embeddings]
            try:
                import faiss
                import numpy as np
                index = faiss.IndexFlatIP(dimensions)
                index.add(np.asarray(normalized, dtype="float32"))
                faiss.write_index(index, str(staged_faiss))
                staged, index_path = staged_faiss, faiss_path
            except (ImportError, RuntimeError, AttributeError):
                staged_json.write_text(json.dumps({"dimensions": dimensions, "vectors": normalized}), encoding="utf-8")
                staged, index_path = staged_json, json_path
            if token:
                token.check()
            # 下面是不可中断的短提交区：失败恢复原文件，数据库整组元数据回滚。
            if index_path.exists():
                backup = index_path.with_name(f"{index_id}.backup")
                index_path.replace(backup)
            try:
                staged.replace(index_path)
                published = True
                self.repository.publish_vector_index(index_id, version_id, model, dimensions, str(index_path), embeddings)
            except Exception:
                if published:
                    index_path.unlink(missing_ok=True)
                if backup is not None:
                    backup.replace(index_path)
                raise
            if backup is not None:
                backup.unlink(missing_ok=True)
            return VectorIndex(index_id, version_id, model, dimensions, str(index_path), len(embeddings), "ready")
        finally:
            staged_faiss.unlink(missing_ok=True)
            staged_json.unlink(missing_ok=True)

    def search(self, version_id: str, query_vector: list[float], top_k: int = 8, model: str = "text-embedding-v4", dimensions: int = 1024) -> list[SearchResult]:
        index = self.repository.find_ready_vector_index(version_id, model, dimensions)
        if not index:
            if self.repository.find_outdated_vector_index(version_id, model, dimensions):
                raise ValueError("旧索引可能缺少源码内容，请先点击“生成向量”重新生成当前版本索引。")
            raise ValueError("当前版本尚未生成向量，请先点击“生成向量”。")
        query = _normalize(query_vector)
        path = Path(index["index_path"])
        scores: list[tuple[int, float]]
        if path.suffix == ".faiss":
            try:
                import faiss
                import numpy as np
                loaded = faiss.read_index(str(path))
                values, rows = loaded.search(np.asarray([query], dtype="float32"), min(top_k, loaded.ntotal))
                scores = [(int(row), float(score)) for row, score in zip(rows[0], values[0]) if int(row) >= 0]
            except (ImportError, RuntimeError, OSError) as exc:
                raise RuntimeError(f"无法加载 FAISS 索引：{type(exc).__name__}") from exc
        else:
            payload = json.loads(path.read_text(encoding="utf-8"))
            scores = sorted(((row, sum(a * b for a, b in zip(query, vector))) for row, vector in enumerate(payload["vectors"])), key=lambda pair: pair[1], reverse=True)[:top_k]
        return [SearchResult(row["chunk_id"], score, vector_row) for vector_row, score in scores for row in [self.repository.embedding_by_row(index["index_id"], vector_row)] if row]
