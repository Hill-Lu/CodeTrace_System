"""阿里云百炼 Embedding 服务。

通过 OpenAI 兼容接口调用 text-embedding-v4。API Key 只由调用方传入，
本模块不写入文件、不打印日志，也不会把密钥放入异常信息。
"""

from __future__ import annotations

import time
import asyncio
import hashlib
import struct
from typing import Any, Callable

from app.models import CodeChunk, EmbeddingResult
from app.models import EMBEDDING_TEXT_VERSION


def chunk_text(chunk: Any) -> str:
    """把代码块的路径、语言、符号和源码拼成可检索文本。"""
    # sqlite3.Row 支持按键读取，但不是 dict，也不提供字段属性。
    # 统一成映射后读取，避免将数据库中的源码误当作缺失字段。
    values = vars(chunk) if isinstance(chunk, CodeChunk) else dict(chunk)
    relative_path = values["relative_path"]
    language = values["language"]
    node_type = values["node_type"]
    symbol = values.get("symbol_name")
    parent = values.get("parent_symbol")
    content = values["content"]
    # text-embedding-v4 单条输入最多 8192 Token；结构化代码块通常较短，这里再加字符上限保护。
    content = (content or "")[:32000]
    return (f"文件路径：{relative_path}\n语言：{language}\n节点类型：{node_type}\n"
            f"符号名称：{symbol or '未命名'}\n父级符号：{parent or '无'}\n源码：\n{content}")


def embedding_input_hash(chunk: Any) -> str:
    return hashlib.sha256(chunk_text(chunk).encode("utf-8")).hexdigest()


def embedding_cache_key(input_hash: str, model: str, dimensions: int,
                        text_version: int = EMBEDDING_TEXT_VERSION) -> str:
    value = f"{input_hash}\0{model}\0{dimensions}\0{text_version}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def pack_vector(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack_vector(data: bytes, length: int) -> list[float]:
    expected = int(length) * 4
    if len(data) != expected:
        raise ValueError("向量缓存长度不匹配")
    return list(struct.unpack(f"<{length}f", data))


class EmbeddingService:
    """负责批量代码块向量化和问题向量化。"""

    def __init__(self, client_factory: Callable[..., Any] | None = None, batch_size: int = 10, retries: int = 2,
                 async_client_factory: Callable[..., Any] | None = None) -> None:
        self.client_factory = client_factory
        self.async_client_factory = async_client_factory
        self.batch_size = max(1, min(batch_size, 10))
        self.retries = max(0, retries)

    def _client(self, api_key: str, base_url: str, timeout: float = 60.0) -> Any:
        if self.client_factory:
            return self.client_factory(api_key=api_key, base_url=base_url, timeout=timeout)
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("未安装 openai 依赖，请先执行 pip install openai") from exc
        return OpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)

    def _request(self, texts: list[str], api_key: str, base_url: str, model: str, dimensions: int) -> list[list[float]]:
        client = self._client(api_key, base_url)
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                response = client.embeddings.create(model=model, input=texts, dimensions=dimensions, encoding_format="float")
                data = sorted(response.data, key=lambda item: item.index)
                return [list(map(float, item.embedding)) for item in data]
            except Exception as exc:
                last_error = exc
                if attempt < self.retries:
                    time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"Embedding 接口调用失败：{type(last_error).__name__}") from last_error

    def embed_chunks(self, chunks: list[Any], api_key: str, base_url: str, model: str = "text-embedding-v4", dimensions: int = 1024) -> list[EmbeddingResult]:
        if not api_key.strip():
            raise ValueError("未配置 Embedding API Key")
        if not base_url.strip():
            raise ValueError("未配置 Embedding API 地址")
        results: list[EmbeddingResult] = []
        for start in range(0, len(chunks), self.batch_size):
            batch = chunks[start:start + self.batch_size]
            vectors = self._request([chunk_text(item) for item in batch], api_key, base_url, model, dimensions)
            if len(vectors) != len(batch):
                raise RuntimeError("Embedding 接口返回数量与请求数量不一致")
            for item, vector in zip(batch, vectors):
                chunk_id = getattr(item, "chunk_id", None) or item["chunk_id"]
                chunk_hash = getattr(item, "chunk_hash", None) or item["chunk_hash"]
                results.append(EmbeddingResult(str(chunk_id), str(chunk_hash), vector, model, dimensions))
        return results

    def embed_query(self, query: str, api_key: str, base_url: str, model: str = "text-embedding-v4", dimensions: int = 1024) -> list[float]:
        if not query.strip():
            raise ValueError("检索问题不能为空")
        vectors = self._request([query], api_key, base_url, model, dimensions)
        if not vectors:
            raise RuntimeError("Embedding 接口没有返回查询向量")
        return vectors[0]

    async def _arequest(self, texts, api_key, base_url, model, dimensions):
        from openai import AsyncOpenAI
        factory = self.async_client_factory or AsyncOpenAI
        client = factory(api_key=api_key, base_url=base_url, timeout=60.0, max_retries=0)
        try:
            return await self._arequest_with_client(client, texts, model, dimensions)
        finally:
            await client.close()

    async def _arequest_with_client(self, client, texts, model, dimensions):
        for attempt in range(self.retries + 1):
            try:
                response = await client.embeddings.create(
                    model=model, input=texts, dimensions=dimensions, encoding_format="float",
                )
                data = sorted(response.data, key=lambda item: item.index)
                return [list(map(float, item.embedding)) for item in data]
            except Exception as exc:
                if attempt == self.retries:
                    raise RuntimeError(f"Embedding 接口调用失败：{type(exc).__name__}") from exc
                await asyncio.sleep(0.8 * (2 ** attempt))

    async def aembed_query(self, query, api_key, base_url, model="text-embedding-v4", dimensions=1024):
        if not query.strip():
            raise ValueError("检索问题不能为空")
        vectors = await self._arequest([query], api_key, base_url, model, dimensions)
        if not vectors:
            raise RuntimeError("Embedding 接口没有返回查询向量")
        return vectors[0]

    async def aembed_queries(self, queries, api_key, base_url, model="text-embedding-v4", dimensions=1024):
        """批量生成问题向量，遵守 text-embedding-v4 每批最多十条的限制。"""
        if not queries or any(not str(item).strip() for item in queries):
            raise ValueError("检索问题不能为空")
        results = []
        for start in range(0, len(queries), self.batch_size):
            batch = queries[start:start + self.batch_size]
            vectors = await self._arequest(batch, api_key, base_url, model, dimensions)
            if len(vectors) != len(batch):
                raise RuntimeError("Embedding 接口返回数量与请求数量不一致")
            results.extend(vectors)
        return results

    async def aembed_chunks(self, chunks, api_key, base_url, model="text-embedding-v4", dimensions=1024):
        results = []
        async for batch_results in self.aembed_batches(chunks, api_key, base_url, model, dimensions, concurrency=1):
            results.extend(batch_results)
        return results

    async def aembed_batches(self, chunks, api_key, base_url, model="text-embedding-v4", dimensions=1024,
                             concurrency: int = 4):
        """共享一个客户端并发处理批次；每次 yield 一个已完成批次，便于断点保存。"""
        if not api_key.strip() or not base_url.strip():
            raise ValueError("请先配置 Embedding API Key 和接口地址")
        from openai import AsyncOpenAI
        factory = self.async_client_factory or AsyncOpenAI
        client = factory(api_key=api_key, base_url=base_url, timeout=60.0, max_retries=0)
        batches = [chunks[start:start + self.batch_size] for start in range(0, len(chunks), self.batch_size)]
        semaphore = asyncio.Semaphore(max(1, int(concurrency)))

        async def run_batch(batch):
            async with semaphore:
                vectors = await self._arequest_with_client(client, [chunk_text(item) for item in batch], model, dimensions)
            if len(vectors) != len(batch):
                raise RuntimeError("Embedding 接口返回数量与请求数量不一致")
            result = []
            for item, vector in zip(batch, vectors):
                values = vars(item) if isinstance(item, CodeChunk) else dict(item)
                result.append(EmbeddingResult(values["chunk_id"], values["chunk_hash"], vector, model, dimensions))
            return result

        tasks = [asyncio.create_task(run_batch(batch)) for batch in batches]
        try:
            for task in asyncio.as_completed(tasks):
                yield await task
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        finally:
            await client.close()
