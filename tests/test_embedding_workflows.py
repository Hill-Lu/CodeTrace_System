"""workflows.embed / EmbeddingService 异步并发、重试、取消与传输层测试（质量报告 A-01）。"""

from __future__ import annotations

import asyncio
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from app import workflows
from app.models import EMBEDDING_TEXT_VERSION, EmbeddingResult
from app.projects.project_service import ProjectService
from app.retrieval.embedding_service import (
    EmbeddingService,
    embedding_cache_key,
    embedding_input_hash,
    pack_vector,
    unpack_vector,
)
from app.retrieval.vector_service import VectorService
from app.storage.database import Repository


class StubToken:
    """最小取消令牌替身；count 便于断言工作流确实检查过取消状态。"""

    def __init__(self):
        self.checks = 0
        self.cancelled = False

    def check(self):
        self.checks += 1
        if self.cancelled:
            raise RuntimeError("任务已停止")


def make_embedding_chunk(index: int) -> dict:
    return {
        "chunk_id": f"chunk-{index}",
        "chunk_hash": f"hash-{index}",
        "relative_path": f"module_{index}.py",
        "language": "python",
        "node_type": "function",
        "symbol_name": f"symbol_{index}",
        "parent_symbol": None,
        "content": f"def symbol_{index}():\n    return {index}\n",
    }


class StubEmbeddingService:
    """离线替身：按固定批大小产出向量，可配置在第 N 批之后失败。"""

    def __init__(self, dimensions=2, batch_size=2, fail_after=None, vector_for=None):
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.fail_after = fail_after
        self.vector_for = vector_for or (lambda chunk: [0.0, 1.0])
        self.requested: list[str] = []
        self.batches = 0

    async def aembed_batches(self, chunks, api_key, base_url, model, dimensions, concurrency=4):
        self.requested.extend([chunk["chunk_id"] for chunk in chunks])
        for start in range(0, len(chunks), self.batch_size):
            batch = chunks[start:start + self.batch_size]
            self.batches += 1
            if self.fail_after is not None and self.batches > self.fail_after:
                raise RuntimeError("Embedding 接口调用失败：OSError")
            yield [
                EmbeddingResult(chunk["chunk_id"], chunk["chunk_hash"],
                                list(self.vector_for(chunk)), model, dimensions)
                for chunk in batch
            ]


class ProjectFixture(unittest.TestCase):
    dimensions = 2
    model = "test-model"

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repository = Repository(self.root / "db.sqlite3")
        project = self.root / "demo"
        project.mkdir()
        for name, symbol in (("alpha.py", "alpha"), ("beta.py", "beta"), ("gamma.py", "gamma")):
            (project / name).write_text(
                f"def {symbol}_one():\n    return 1\n\ndef {symbol}_two():\n    return 2\n",
                encoding="utf-8",
            )
        self.version = ProjectService(self.repository, self.root / "storage").import_directory(project)
        self.chunks = self.repository.list_chunks(self.version.version_id)
        self.assertGreaterEqual(len(self.chunks), 2)
        self.config = {"api_key": "test-key", "base_url": "https://example.invalid/v1",
                       "model": self.model, "dimensions": self.dimensions}

    def tearDown(self):
        self.temp.cleanup()

    def cache_vector(self, chunk, vector):
        input_hash = embedding_input_hash(chunk)
        key = embedding_cache_key(input_hash, self.model, self.dimensions)
        self.repository.save_embedding_cache_batch([(
            key, input_hash, self.model, self.dimensions, EMBEDDING_TEXT_VERSION,
            pack_vector(vector), len(vector),
        )])
        return key

    def run_embed(self, embedding, vectors, chunks, token=None, emit=None):
        return asyncio.run(workflows.embed(
            embedding, vectors, self.version.version_id, chunks, self.config,
            token or StubToken(), emit or (lambda name, payload: None),
        ))


class WorkflowEmbedTests(ProjectFixture):
    def test_cache_hit_only_requests_missing_chunks_and_publishes_searchable_index(self):
        cached, missing = self.chunks[0], self.chunks[1:]
        key = self.cache_vector(cached, [1.0, 0.0])
        embedding = StubEmbeddingService()
        vectors = VectorService(self.root / "storage", self.repository)
        events = []

        index = self.run_embed(embedding, vectors, self.chunks,
                               emit=lambda name, payload: events.append((name, payload)))

        self.assertEqual(index.chunk_count, len(self.chunks))
        self.assertTrue(Path(index.index_path).is_file())
        self.assertEqual(embedding.requested, [chunk["chunk_id"] for chunk in missing])
        hits = vectors.search(self.version.version_id, [1.0, 0.0], 1, self.model, self.dimensions)
        self.assertEqual([hit.chunk_id for hit in hits], [cached["chunk_id"]])
        self.assertAlmostEqual(hits[0].score, 1.0, places=5)
        progress = [payload for name, payload in events if name == "progress"]
        self.assertEqual(progress[0], {"total": len(self.chunks), "reused": 1, "generated": 0,
                                        "remaining": len(self.chunks) - 1})
        self.assertEqual(progress[-1]["generated"], len(missing))
        self.assertEqual(progress[-1]["remaining"], 0)
        stored = self.repository.find_cached_embeddings([key])[key]
        self.assertEqual(unpack_vector(stored["vector_data"], stored["vector_length"]), [1.0, 0.0])

    def test_failed_batch_keeps_committed_cache_and_publishes_no_index(self):
        embedding = StubEmbeddingService(fail_after=1)
        vectors = VectorService(self.root / "storage", self.repository)

        with self.assertRaises(RuntimeError):
            self.run_embed(embedding, vectors, self.chunks)

        committed = [self.cache_key_of(chunk) for chunk in self.chunks[:2]]
        self.assertEqual(len(self.repository.find_cached_embeddings(committed)), 2)
        self.assertIsNone(self.repository.find_ready_vector_index(
            self.version.version_id, self.model, self.dimensions))

    def cache_key_of(self, chunk):
        return embedding_cache_key(embedding_input_hash(chunk), self.model, self.dimensions)

    def test_missing_chunk_list_is_paged_from_repository(self):
        vectors = VectorService(self.root / "storage", self.repository)
        index = self.run_embed(StubEmbeddingService(), vectors, None)
        self.assertEqual(index.chunk_count, len(self.chunks))

    def test_empty_chunk_list_raises_clear_error(self):
        vectors = VectorService(self.root / "storage", self.repository)
        with self.assertRaisesRegex(ValueError, "没有可向量化的代码块"):
            self.run_embed(StubEmbeddingService(), vectors, [])

    def test_index_build_falls_back_when_stream_api_is_missing(self):
        vectors = LegacyVectors(self.repository)
        token = StubToken()

        index = self.run_embed(StubEmbeddingService(), vectors, self.chunks, token=token)

        self.assertEqual(index.chunk_count, len(self.chunks))
        self.assertEqual(len(vectors.results), len(self.chunks))
        self.assertEqual({item.chunk_id for item in vectors.results},
                         {chunk["chunk_id"] for chunk in self.chunks})
        self.assertIs(vectors.token, token)
        self.assertEqual(vectors.dimensions, self.dimensions)
        self.assertGreater(token.checks, 0)

    def test_incomplete_cache_raises_instead_of_publishing_partial_index(self):
        embedding = StubEmbeddingService(batch_size=2)
        embedding.aembed_batches = _dropping_batches(embedding)
        vectors = LegacyVectors(self.repository)

        with self.assertRaisesRegex(RuntimeError, "向量缓存不完整"):
            self.run_embed(embedding, vectors, self.chunks)


def _dropping_batches(embedding):
    async def aembed_batches(chunks, api_key, base_url, model, dimensions, concurrency=4):
        if chunks:
            yield [EmbeddingResult(chunks[0]["chunk_id"], chunks[0]["chunk_hash"], [0.0, 1.0],
                                   model, dimensions)]
    return aembed_batches


class LegacyVectors:
    """只有同步 build_index 的旧版向量服务替身。"""

    def __init__(self, repository):
        self.repository = repository
        self.results = []
        self.token = None
        self.dimensions = None

    def build_index(self, version_id, results, model, dimensions, token=None):
        self.results = list(results)
        self.token = token
        self.dimensions = dimensions
        return SimpleNamespace(chunk_count=len(self.results), index_path="memory")


class HangingEmbeddingClient:
    """前 allow 个请求立即返回，其余请求挂起直到被取消。"""

    def __init__(self, allow=2):
        self.allow = allow
        self.calls = 0
        self.cancelled = 0
        self.closed = False
        self.in_flight = 0
        self.max_in_flight = 0
        self.embeddings = SimpleNamespace(create=self.create)

    async def create(self, **kwargs):
        self.calls += 1
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.calls > self.allow:
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.cancelled += 1
                    raise
            count = len(kwargs.get("input") or [])
            return SimpleNamespace(data=[SimpleNamespace(index=index, embedding=[1.0, 2.0])
                                         for index in range(count)])
        finally:
            self.in_flight -= 1

    async def close(self):
        self.closed = True


class ConcurrentBatchTests(unittest.TestCase):
    base_url = "https://example.invalid/v1"

    def make_service(self, client, **kwargs):
        return EmbeddingService(async_client_factory=lambda **_: client, **kwargs)

    def test_four_way_concurrency_cancels_pending_batches_and_closes_client(self):
        client = HangingEmbeddingClient(allow=2)
        service = self.make_service(client, batch_size=1, retries=0)
        chunks = [make_embedding_chunk(index) for index in range(4)]

        async def scenario():
            generator = service.aembed_batches(chunks, "test-key", self.base_url,
                                              "test-model", 2, concurrency=4)
            delivered = []
            try:
                delivered.append(await generator.__anext__())
                await asyncio.sleep(0.01)
                started = client.calls
                delivered.append(await generator.__anext__())
            finally:
                await generator.aclose()
            return delivered, started

        delivered, started = asyncio.run(scenario())

        self.assertEqual([[item.chunk_id for item in batch] for batch in delivered],
                         [["chunk-0"], ["chunk-1"]])
        self.assertEqual(started, 4)  # 4 路并发：剩余两个请求已发出
        self.assertEqual(client.cancelled, 2)
        self.assertTrue(client.closed)

    def test_serial_concurrency_never_starts_more_than_one_request(self):
        client = HangingEmbeddingClient(allow=2)
        service = self.make_service(client, batch_size=1, retries=0)
        chunks = [make_embedding_chunk(index) for index in range(4)]

        async def scenario():
            generator = service.aembed_batches(chunks, "test-key", self.base_url,
                                              "test-model", 2, concurrency=1)
            delivered = []
            try:
                delivered.append(await generator.__anext__())
                delivered.append(await generator.__anext__())
            finally:
                await generator.aclose()
            return delivered

        delivered = asyncio.run(scenario())

        self.assertEqual(len(delivered), 2)
        self.assertEqual(client.max_in_flight, 1)  # 并发度为 1 时任何时刻只有一个在途请求
        self.assertEqual(client.cancelled, 1)
        self.assertTrue(client.closed)

    def test_batch_with_wrong_vector_count_is_rejected(self):
        class ShortClient:
            def __init__(self):
                self.closed = False
                self.embeddings = SimpleNamespace(create=self.create)

            async def create(self, **kwargs):
                return SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])])

            async def close(self):
                self.closed = True

        client = ShortClient()
        service = self.make_service(client, batch_size=2, retries=0)

        async def collect():
            return [batch async for batch in service.aembed_batches(
                [make_embedding_chunk(0), make_embedding_chunk(1)], "test-key",
                self.base_url, "test-model", 2)]

        with self.assertRaisesRegex(RuntimeError, "返回数量与请求数量不一致"):
            asyncio.run(collect())
        self.assertTrue(client.closed)


class AsyncRetryTests(unittest.TestCase):
    def test_transient_errors_recover_with_exponential_backoff(self):
        attempts = {"count": 0}
        delays = []

        class Client:
            def __init__(self):
                self.embeddings = SimpleNamespace(create=self.create)

            async def create(self, **kwargs):
                attempts["count"] += 1
                if attempts["count"] < 3:
                    raise OSError("temporary disconnection")
                return SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.5, 0.25])])

        async def fake_sleep(delay):
            delays.append(delay)

        service = EmbeddingService(retries=2)
        with patch("app.retrieval.embedding_service.asyncio.sleep", fake_sleep):
            vectors = asyncio.run(service._arequest_with_client(Client(), ["代码块"], "test-model", 2))

        self.assertEqual(vectors, [[0.5, 0.25]])
        self.assertEqual(attempts["count"], 3)
        self.assertEqual(delays, [0.8, 1.6])

    def test_exhausted_retries_raise_redacted_error(self):
        class Client:
            def __init__(self):
                self.embeddings = SimpleNamespace(create=self.create)

            async def create(self, **kwargs):
                raise OSError("401 invalid key sk-secret-value")

        async def fake_sleep(delay):
            pass

        service = EmbeddingService(retries=1)
        with patch("app.retrieval.embedding_service.asyncio.sleep", fake_sleep):
            with self.assertRaises(RuntimeError) as raised:
                asyncio.run(service._arequest_with_client(Client(), ["代码块"], "test-model", 2))

        self.assertIn("Embedding 接口调用失败：OSError", str(raised.exception))
        self.assertNotIn("sk-secret-value", str(raised.exception))


class BatchQueryTests(unittest.TestCase):
    def test_queries_are_split_into_batches_of_ten_and_keep_index_order(self):
        batches = []
        clients = []

        class Client:
            def __init__(self):
                self.closed = False
                self.embeddings = SimpleNamespace(create=self.create)

            async def create(self, **kwargs):
                inputs = list(kwargs["input"])
                base = len(batches) * 1000
                batches.append(inputs)
                return SimpleNamespace(data=[
                    SimpleNamespace(index=index, embedding=[float(base + index), 1.0])
                    for index in range(len(inputs))
                ])

            async def close(self):
                self.closed = True

        def factory(**kwargs):
            client = Client()
            clients.append(client)
            return client

        service = EmbeddingService(async_client_factory=factory, batch_size=10, retries=0)
        queries = [f"问题 {index}" for index in range(25)]

        vectors = asyncio.run(service.aembed_queries(queries, "test-key",
                                                     "https://example.invalid/v1",
                                                     "text-embedding-v4", 2))

        self.assertEqual([len(batch) for batch in batches], [10, 10, 5])
        self.assertEqual(batches[0], queries[:10])
        self.assertEqual(batches[-1], queries[20:])
        self.assertEqual(vectors[0], [0.0, 1.0])
        self.assertEqual(vectors[10], [1000.0, 1.0])
        self.assertEqual(vectors[24], [2004.0, 1.0])
        self.assertEqual(len(vectors), len(queries))
        self.assertTrue(all(client.closed for client in clients))

    def test_empty_query_is_rejected_before_any_request(self):
        service = EmbeddingService(batch_size=10, retries=0)
        with self.assertRaisesRegex(ValueError, "检索问题不能为空"):
            asyncio.run(service.aembed_queries(["有效问题", "  "], "test-key",
                                               "https://example.invalid/v1"))


class ConnectionTestClients:
    """test_connection 用的 AsyncOpenAI 替身（支持 async with）。"""

    def __init__(self, dimensions=4, chat_error=None):
        self.dimensions = dimensions
        self.chat_error = chat_error
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create_chat))
        self.embeddings = SimpleNamespace(create=self.create_embedding)

    async def create_chat(self, **kwargs):
        if self.chat_error is not None:
            raise self.chat_error
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])

    async def create_embedding(self, **kwargs):
        return SimpleNamespace(data=[SimpleNamespace(embedding=[0.0] * self.dimensions)])

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class TestConnectionTests(unittest.TestCase):
    def test_chat_connection_succeeds(self):
        with patch("openai.AsyncOpenAI", return_value=ConnectionTestClients()):
            message = asyncio.run(workflows.test_connection("chat", {
                "api_key": "test-key", "base_url": "https://example.invalid/v1", "model": "qwen"}))

        self.assertIn("Chat API 连接成功", message)
        self.assertIn("qwen", message)

    def test_chat_connection_failure_is_propagated(self):
        with patch("openai.AsyncOpenAI", return_value=ConnectionTestClients(chat_error=OSError("offline"))):
            with self.assertRaises(OSError):
                asyncio.run(workflows.test_connection("chat", {
                    "api_key": "test-key", "base_url": "https://example.invalid/v1", "model": "qwen"}))

    def test_embedding_connection_reports_returned_dimensions(self):
        with patch("openai.AsyncOpenAI", return_value=ConnectionTestClients(dimensions=4)):
            message = asyncio.run(workflows.test_connection("embedding", {
                "api_key": "test-key", "base_url": "https://example.invalid/v1",
                "model": "text-embedding-v4", "dimensions": 4}))

        self.assertIn("连接成功，返回维度 4", message)

    def test_embedding_dimension_mismatch_raises_value_error(self):
        with patch("openai.AsyncOpenAI", return_value=ConnectionTestClients(dimensions=4)):
            with self.assertRaisesRegex(ValueError, "接口返回维度 4，与配置的 8 不一致"):
                asyncio.run(workflows.test_connection("embedding", {
                    "api_key": "test-key", "base_url": "https://example.invalid/v1",
                    "model": "text-embedding-v4", "dimensions": 8}))


class LoopbackTransportTests(unittest.TestCase):
    """真实 HTTP 栈：环回桩服务模拟 429 限流与畸形 JSON，验证 SDK + 重试路径。"""

    def test_loopback_server_retries_429_and_malformed_json_then_succeeds(self):
        requests_seen = []
        payload = json.dumps({
            "object": "list", "model": "text-embedding-v4",
            "data": [{"object": "embedding", "index": 0, "embedding": [0.25, 0.75]}],
            "usage": {"prompt_tokens": 3, "total_tokens": 3},
        }).encode()

        def reply(handler, status, body):
            handler.send_response(status)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                requests_seen.append(self.path)
                if len(requests_seen) == 1:
                    reply(self, 429, json.dumps({
                        "error": {"message": "rate limited", "type": "rate_limit_error"}}).encode())
                elif len(requests_seen) == 2:
                    reply(self, 200, b"{not-json")
                else:
                    reply(self, 200, payload)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        try:
            import openai
            from openai import OpenAI

            client_cls = getattr(openai, "DefaultHttpxClient", None)
            if client_cls is None:
                import httpx
                client_cls = httpx.Client

            with client_cls(trust_env=False) as http_client:
                service = EmbeddingService(
                    client_factory=lambda **kwargs: OpenAI(
                        api_key="test-key", base_url=base_url, timeout=10.0, max_retries=0,
                        http_client=http_client),
                    retries=2,
                )
                with patch("app.retrieval.embedding_service.time.sleep"):
                    vector = service.embed_query("环回限流与畸形响应", "test-key", base_url,
                                                 "text-embedding-v4", 2)
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)

        self.assertEqual(vector, [0.25, 0.75])
        self.assertEqual(len(requests_seen), 3)
        self.assertTrue(all(path.endswith("/embeddings") for path in requests_seen))


if __name__ == "__main__":
    unittest.main()
