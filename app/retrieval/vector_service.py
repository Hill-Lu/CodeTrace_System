"""本地向量索引服务。"""

from __future__ import annotations

import json
import math
import hashlib
from pathlib import Path
from uuid import uuid4

from app.models import EMBEDDING_TEXT_VERSION, EmbeddingResult, SearchResult, VectorIndex


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def _write_faiss_index(index, path: Path) -> None:
    """Let Python handle Unicode filenames instead of the native narrow-path API."""
    import faiss
    with path.open("wb") as stream:
        writer = faiss.PyCallbackIOWriter(stream.write)
        faiss.write_index(index, writer)


def _read_faiss_index(path: Path):
    import faiss
    with path.open("rb") as stream:
        reader = faiss.PyCallbackIOReader(stream.read)
        return faiss.read_index(reader)


class VectorService:
    """优先使用 FAISS；后备使用 NumPy 磁盘矩阵和分块检索。"""

    def __init__(self, storage_root: Path, repository) -> None:
        self.storage_root = storage_root
        self.repository = repository

    @staticmethod
    def _write_metadata(path: Path, metadata) -> None:
        sidecar = path.with_name("metadata.json")
        temporary = path.with_name("metadata.tmp.json")
        temporary.write_text(json.dumps({"rows": [
            {"vector_row": number, "chunk_id": item[0], "chunk_hash": item[1]}
            for number, item in enumerate(metadata)]}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(sidecar)

    def _paths(self, project_id: str, version_id: str, model: str,
               dimensions: int) -> tuple[Path, Path]:
        model_key = hashlib.sha256(model.encode("utf-8")).hexdigest()[:12]
        folder = (self.storage_root / "indexes" / project_id / version_id /
                  f"{model_key}-{dimensions}-v{EMBEDDING_TEXT_VERSION}")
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
        faiss_path, json_path = self._paths(
            self.repository.project_id_for_version(version_id), version_id, model, dimensions
        )
        faiss_path.parent.mkdir(parents=True, exist_ok=True)
        staged_faiss = faiss_path.with_name(f"{index_id}.tmp.faiss")
        npy_path = json_path.with_name("vectors.npy")
        staged_json = npy_path.with_name(f"{index_id}.tmp.npy")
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
                _write_faiss_index(index, staged_faiss)
                staged, index_path = staged_faiss, faiss_path
            except (ImportError, RuntimeError, AttributeError):
                import numpy as np
                np.save(staged_json, np.asarray(normalized, dtype="float32"))
                staged, index_path = staged_json, npy_path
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
            if index_path.suffix == ".npy":
                self._write_metadata(index_path, [(item.chunk_id, item.chunk_hash) for item in embeddings])
            return VectorIndex(index_id, version_id, model, dimensions, str(index_path), len(embeddings), "ready")
        finally:
            staged_faiss.unlink(missing_ok=True)
            staged_json.unlink(missing_ok=True)

    def build_index_stream(self, version_id: str, items, chunk_count: int,
                           model: str = "text-embedding-v4", dimensions: int = 1024,
                           token=None) -> VectorIndex:
        """从可迭代向量流构建索引，FAISS 路径按小批加入，避免复制整份 Python 列表。"""
        existing = self.repository.find_ready_vector_index(version_id, model, dimensions)
        if existing and Path(existing["index_path"]).is_file():
            return VectorIndex(existing["index_id"], existing["version_id"], existing["model"], existing["dimensions"], existing["index_path"], existing["chunk_count"], existing["status"], existing["error_message"])
        if chunk_count <= 0:
            raise ValueError("当前版本没有可向量化的代码块")
        index_id = str(uuid4())
        faiss_path, json_path = self._paths(self.repository.project_id_for_version(version_id), version_id, model, dimensions)
        faiss_path.parent.mkdir(parents=True, exist_ok=True)
        staged_faiss = faiss_path.with_name(f"{index_id}.tmp.faiss")
        npy_path = json_path.with_name("vectors.npy")
        staged_json = npy_path.with_name(f"{index_id}.tmp.npy")
        backup = None
        published = False
        metadata = []
        try:
            if token:
                token.check()
            try:
                import faiss
                import numpy as np
            except ImportError:
                faiss = None
            if faiss is not None:
                index = faiss.IndexFlatIP(dimensions)
                batch: list[list[float]] = []
                for chunk_id, chunk_hash, vector in items:
                    if token:
                        token.check()
                    if len(vector) != dimensions:
                        raise ValueError("Embedding 向量维度与配置不一致")
                    batch.append(_normalize(vector))
                    metadata.append((chunk_id, chunk_hash))
                    if len(batch) >= 512:
                        index.add(np.asarray(batch, dtype="float32"))
                        batch.clear()
                if batch:
                    index.add(np.asarray(batch, dtype="float32"))
                _write_faiss_index(index, staged_faiss)
                staged, index_path = staged_faiss, faiss_path
            else:
                import numpy as np
                matrix = np.lib.format.open_memmap(staged_json, mode="w+", dtype="float32",
                                                   shape=(chunk_count, dimensions))
                row_number = 0
                for chunk_id, chunk_hash, vector in items:
                    if token:
                        token.check()
                    if len(vector) != dimensions:
                        raise ValueError("Embedding 向量维度与配置不一致")
                    if row_number >= chunk_count:
                        raise RuntimeError("向量数量与代码块数量不一致")
                    matrix[row_number] = _normalize(vector)
                    row_number += 1
                    metadata.append((chunk_id, chunk_hash))
                matrix.flush()
                del matrix
                staged, index_path = staged_json, npy_path
            if len(metadata) != chunk_count:
                raise RuntimeError("向量数量与代码块数量不一致")
            if index_path.exists():
                backup = index_path.with_name(f"{index_id}.backup")
                index_path.replace(backup)
            try:
                staged.replace(index_path)
                published = True
                self.repository.publish_vector_index_rows(
                    index_id, version_id, model, dimensions, str(index_path), chunk_count, metadata
                )
            except Exception:
                if published:
                    index_path.unlink(missing_ok=True)
                if backup is not None:
                    backup.replace(index_path)
                raise
            if backup is not None:
                backup.unlink(missing_ok=True)
            if index_path.suffix == ".npy":
                self._write_metadata(index_path, metadata)
            return VectorIndex(index_id, version_id, model, dimensions, str(index_path), chunk_count, "ready")
        finally:
            staged_faiss.unlink(missing_ok=True)
            staged_json.unlink(missing_ok=True)

    def search_batch(self, version_id: str, query_vectors: list[list[float]], top_k: int = 8,
                     model: str = "text-embedding-v4", dimensions: int = 1024) -> list[list[SearchResult]]:
        """一次加载索引并批量检索多个查询向量，单次 SQLite 批量查回映射，消除 N+1。"""
        if not query_vectors:
            return []
        index = self.repository.find_ready_vector_index(version_id, model, dimensions)
        if not index:
            if self.repository.find_outdated_vector_index(version_id, model, dimensions):
                raise ValueError("旧索引可能缺少源码内容，请先点击“生成向量”重新生成当前版本索引。")
            raise ValueError("当前版本尚未生成向量，请先点击“生成向量”。")
        queries = [_normalize(vector) for vector in query_vectors]
        path = Path(index["index_path"])
        batch_scores: list[list[tuple[int, float]]]
        if path.suffix == ".faiss":
            try:
                import faiss
                import numpy as np
                loaded = _read_faiss_index(path)
                limit = min(top_k, loaded.ntotal)
                if limit <= 0:
                    batch_scores = [[] for _ in queries]
                else:
                    values, rows = loaded.search(np.asarray(queries, dtype="float32"), limit)
                    batch_scores = [
                        [(int(row), float(score)) for row, score in zip(query_rows, query_values) if int(row) >= 0]
                        for query_rows, query_values in zip(rows, values)
                    ]
            except (ImportError, RuntimeError, OSError) as exc:
                raise RuntimeError(f"无法加载 FAISS 索引：{type(exc).__name__}") from exc
        else:
            import numpy as np
            if path.suffix == ".json":
                payload = json.loads(path.read_text(encoding="utf-8"))
                npy_path = path.with_name("vectors.npy")
                temporary = path.with_name("vectors.migrating.npy")
                np.save(temporary, np.asarray(payload["vectors"], dtype="float32"))
                temporary.replace(npy_path)
                self.repository.update_vector_index_path(index["index_id"], str(npy_path))
                rows = self.repository.list_embedding_rows(index["index_id"])
                self._write_metadata(npy_path, [(row["chunk_id"], row["chunk_hash"]) for row in rows])
                path = npy_path
            if not path.is_file():
                raise FileNotFoundError(f"向量索引文件不存在：{path}")
            matrix = np.load(path, mmap_mode="r")
            if matrix.ndim != 2 or matrix.shape[1] != dimensions:
                raise ValueError("向量索引维度不匹配，请重新生成向量")
            query_matrix = np.asarray(queries, dtype="float32")
            accumulated: list[list[tuple[int, float]]] = [[] for _ in queries]
            for start in range(0, len(matrix), 8192):
                block_scores = np.matmul(matrix[start:start + 8192], query_matrix.T)
                count = min(top_k, len(block_scores))
                if not count:
                    continue
                for q_idx in range(len(queries)):
                    col = block_scores[:, q_idx]
                    selected = np.argpartition(col, -count)[-count:]
                    accumulated[q_idx].extend((start + int(row), float(col[row])) for row in selected)
            batch_scores = []
            for scores in accumulated:
                scores.sort(key=lambda item: item[1], reverse=True)
                batch_scores.append(scores[:top_k])
        all_rows = [vector_row for scores in batch_scores for vector_row, _score in scores]
        if hasattr(self.repository, "embeddings_by_rows"):
            row_map = self.repository.embeddings_by_rows(index["index_id"], all_rows)
        else:
            row_map = {}
            for vector_row in dict.fromkeys(all_rows):
                found = self.repository.embedding_by_row(index["index_id"], vector_row)
                if found:
                    row_map[vector_row] = found
        return [
            [SearchResult(row_map[vector_row]["chunk_id"], score, vector_row)
             for vector_row, score in scores if vector_row in row_map]
            for scores in batch_scores
        ]

    def search(self, version_id: str, query_vector: list[float], top_k: int = 8, model: str = "text-embedding-v4", dimensions: int = 1024) -> list[SearchResult]:
        return self.search_batch(version_id, [query_vector], top_k, model, dimensions)[0]
