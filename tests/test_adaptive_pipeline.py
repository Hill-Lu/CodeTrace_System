"""自适应检索、分批评分和可靠度的可重复离线测试。"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.qa.assessment_service import EvidenceAssessmentService
from app.storage.database import Repository
from app.qa.evidence_service import candidate_count, calculate_reliability, fallback_query_plan
from app.qa.evidence_service import evidence_score
from app.projects.project_service import ProjectService
from app.retrieval.relation_service import extract_symbol_relations
from app.retrieval.retrieval_service import RetrievalService
from app.retrieval.vector_service import VectorService
from app.models import EmbeddingResult, STRUCTURED_CHUNK_MODE
from app.workflows import answer


class AdaptivePipelineTests(unittest.TestCase):
    def test_no_relevant_evidence_still_streams_and_saves_chat(self):
        # 空检索和全部不相关都属于正常回答，不能伪造零分或代码引用。
        for has_candidate in (False, True):
            with self.subTest(has_candidate=has_candidate), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                project = root / "project"
                project.mkdir()
                (project / "demo.py").write_text("def hello():\n return 1\n", encoding="utf-8")
                repo = Repository(root / "db.sqlite3")
                version = ProjectService(repo, root / "storage").import_directory(project)
                row = dict(repo.list_chunks(version.version_id)[0])
                rows = [row] if has_candidate else []
                analyses = {row["chunk_id"]: {"display": False, "evidence_role": "irrelevant", "evidence_score": .1}}
                events, contexts = [], []
                class Chat:
                    async def astream_answer(self, question, context, *_):
                        contexts.append(context)
                        yield "你好！"
                        yield "有什么可以帮你？"
                token = SimpleNamespace(check=lambda: None)
                config = {"api_key": "fake", "base_url": "https://example.invalid", "model": "test"}
                with patch.object(RetrievalService, "retrieve", AsyncMock(return_value={
                    "rows": rows, "scores": {row["chunk_id"]: .8}, "stats": {"total_chunks": 1}
                })), patch.object(EvidenceAssessmentService, "plan", AsyncMock(return_value=fallback_query_plan("你好"))), \
                    patch.object(EvidenceAssessmentService, "assess_batches", AsyncMock(return_value=(analyses, {}))) as assess, \
                    patch.object(EvidenceAssessmentService, "calibrate", AsyncMock()) as calibrate, \
                    patch.object(EvidenceAssessmentService, "verify_answer", AsyncMock()) as verify:
                    result = asyncio.run(answer(None, None, repo, Chat(), version.version_id, "你好",
                                                config, config, token, lambda *event: events.append(event)))
                self.assertEqual(assess.await_count, int(has_candidate))
                calibrate.assert_not_awaited()
                verify.assert_not_awaited()
                self.assertIn("[NO_CODE_EVIDENCE]", contexts[0])
                self.assertEqual(result["answer"], "你好！有什么可以帮你？")
                self.assertEqual([value for kind, value in events if kind == "text"], ["你好！", "有什么可以帮你？"])
                self.assertEqual(result["score_mode"], "no_code_evidence")
                self.assertEqual(result["evidence"], [])
                self.assertIsNone(result["average_score"])
                self.assertIsNone(result["reliability"])
                message_id = repo.save_completed_answer("chat", version.project_id, "你好", result["answer"],
                    [], None, "不适用", "未使用代码证据", "2026-01-01", result)
                saved = repo.get_answer_assessment(message_id)
                self.assertEqual(saved["score_mode"], "no_code_evidence")
                self.assertEqual(saved["reliability_level"], "不适用")
                self.assertIsNone(saved["reliability_score"])
                with repo.connection() as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 2)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM evidences").fetchone()[0], 0)

    def test_no_evidence_prompt_does_not_invent_project_facts(self):
        from app.qa.chat_service import ChatService
        messages = ChatService._messages("这个项目如何登录？", "[NO_CODE_EVIDENCE]", "fake",
                                         "https://example.invalid", "test")
        self.assertIn("不要凭通用知识编造", messages[0]["content"])
        self.assertIn("直接、自然地回答", messages[0]["content"])

    def test_calibrated_irrelevant_evidence_is_excluded(self):
        from app.workflows import _select_evidence
        self.assertEqual(_select_evidence([{"chunk_id": "c"}], {
            "c": {"display": True, "evidence_role": "irrelevant"}}, {},
            fallback_query_plan("你好"), "standard", True), [])

    def test_candidate_limits_use_actual_project_size(self):
        for total in (0, 1, 5, 8):
            self.assertEqual(candidate_count(total), total)
        self.assertEqual(candidate_count(9), 9)
        self.assertEqual(candidate_count(100), 16)
        self.assertEqual(candidate_count(1000), 24)
        self.assertEqual(candidate_count(50000), 32)
        self.assertEqual(candidate_count(50000, "deep"), 64)

    def test_small_project_includes_all_chunks_even_with_partial_vector_hits(self):
        rows = [{"chunk_id": str(i), "relative_path": f"{i}.py", "symbol_name": f"f{i}",
                 "node_type": "function", "start_line": 1, "end_line": 2, "chunk_hash": str(i)}
                for i in range(5)]
        class Repo:
            def count_chunks(self, _): return 5
            def list_chunks(self, _): return rows
            def list_chunks_by_ids(self, _, ids): return [row for key in ids for row in rows if row["chunk_id"] == key]
        class Embedding:
            async def aembed_query(self, *_): return [1.0]
        class Vectors:
            def search(self, *_): return [SimpleNamespace(chunk_id="0", score=.8)]
        config = {"api_key": "x", "base_url": "https://example.invalid", "model": "m", "dimensions": 1}
        result = asyncio.run(RetrievalService(Repo(), Vectors(), Embedding()).retrieve(
            "v", "all", "standard", config))
        self.assertEqual(len(result["rows"]), 5)

    def test_assessment_batches_and_programmatic_score(self):
        class Chat:
            def __init__(self): self.calls = 0
            async def json_completion(self, _system, payload, _config):
                self.calls += 1
                return {"items": [{"block_id": row["block_id"], "relevance": .9,
                         "direct_support": .8, "completeness": .7, "structural_consistency": .9,
                         "evidence_role": "direct", "supports_aspects": ["a1"],
                         "display": True, "reason": "源码直接声明", "evidence_points": ["声明"],
                         "limitations": "无"} for row in payload["source_data_begin"]]}
        rows = [{"chunk_id": str(i), "relative_path": f"f{i}.py", "symbol_name": f"f{i}",
                 "parent_symbol": None, "node_type": "function", "parse_mode": STRUCTURED_CHUNK_MODE,
                 "start_line": 1, "end_line": 2, "content": f"def f{i}(): pass"} for i in range(13)]
        chat = Chat()
        assessed, stats = asyncio.run(EvidenceAssessmentService(chat).assess_batches(
            "这些函数在哪里", fallback_query_plan("这些函数在哪里"), rows,
            {"api_key": "x", "base_url": "https://example.invalid", "model": "m"}))
        self.assertEqual(chat.calls, 3)
        self.assertEqual(len(assessed), 13)
        self.assertEqual(stats["batches"], 3)
        self.assertAlmostEqual(assessed["0"]["evidence_score"], .83)

    def test_context_overflow_splits_to_single_candidate(self):
        class SmallContextChat:
            def __init__(self): self.sizes = []
            async def json_completion(self, _system, payload, _config):
                batch = payload["source_data_begin"]
                self.sizes.append(len(batch))
                if len(batch) > 1:
                    raise RuntimeError("maximum context length exceeded")
                return {"items": [{"block_id": batch[0]["block_id"], "relevance": .8,
                         "direct_support": .8, "completeness": .8, "structural_consistency": .8,
                         "evidence_role": "direct", "supports_aspects": ["a1"], "display": True}]}
        rows = [{"chunk_id": str(i), "relative_path": f"f{i}.py", "symbol_name": f"f{i}",
                 "parent_symbol": None, "node_type": "function", "parse_mode": STRUCTURED_CHUNK_MODE,
                 "start_line": 1, "end_line": 2, "content": "def f(): pass"} for i in range(6)]
        chat = SmallContextChat()
        assessed, stats = asyncio.run(EvidenceAssessmentService(chat).assess_batches(
            "函数", fallback_query_plan("函数"), rows,
            {"api_key": "x", "base_url": "https://example.invalid", "model": "m"}))
        self.assertEqual(len(assessed), 6)
        self.assertIn(6, chat.sizes)
        self.assertIn(3, chat.sizes)
        self.assertIn(1, chat.sizes)
        self.assertGreater(stats["overflow_retries"], 0)

    def test_multidimensional_score_rejects_nonfinite_value(self):
        with self.assertRaises(ValueError):
            evidence_score({"relevance": float("nan"), "direct_support": .8,
                            "completeness": .8, "structural_consistency": .8}, STRUCTURED_CHUNK_MODE, False)

    def test_reliability_is_calculated_not_accepted_from_model(self):
        plan = fallback_query_plan("函数在哪里")
        result = calculate_reliability(plan, [{"evidence_score": .9}], {
            "aspects": [{"aspect_id": "a1", "status": "covered"}],
            "claims": [{"status": "supported"}],
            "citation_checks": [{"status": "valid"}], "contradictions": [],
            "reliability_score": 1.0})
        self.assertAlmostEqual(result["score"], .96)
        self.assertEqual(result["level"], "高")

    def test_relation_targets_only_bind_when_unique(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "project"
            project.mkdir()
            (project / "demo.py").write_text("def target():\n    return 1\n\ndef caller():\n    return target()\n", encoding="utf-8")
            repo = Repository(root / "db.sqlite3")
            version = ProjectService(repo, root / "storage").import_directory(project)
            with repo.connection() as conn:
                records = conn.execute("SELECT relation_type, target_symbol, target_chunk_id FROM symbol_relations").fetchall()
            self.assertTrue(any(item[0] == "calls" and item[1] == "target" and item[2] for item in records))

    def test_four_languages_extract_ast_relations(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "project"
            project.mkdir()
            samples = {
                "demo.py": "from api import Service\nclass Child(Base):\n def run(self):\n  return Service()\n",
                "Demo.java": "import a.Service; class Child extends Base implements I { void run(){new Service(); helper();} }",
                "demo.js": 'import {Service} from "./a"; class Child extends Base { run(){new Service(); helper();} }',
                "demo.ts": 'import {Service} from "./a"; class Child extends Base implements I { run(){new Service(); helper();} }',
            }
            for name, source in samples.items():
                (project / name).write_text(source, encoding="utf-8")
            repo = Repository(root / "db.sqlite3")
            version = ProjectService(repo, root / "storage").import_directory(project)
            with repo.connection() as conn:
                rows = conn.execute("SELECT f.language, r.relation_type FROM symbol_relations r "
                                    "JOIN code_chunks c ON c.chunk_id=r.source_chunk_id "
                                    "JOIN files f ON f.file_id=c.file_id WHERE r.version_id=?",
                                    (version.version_id,)).fetchall()
            by_language = {}
            for language, relation in rows:
                by_language.setdefault(language, set()).add(relation)
            for language in ("python", "java", "javascript", "typescript"):
                self.assertIn("extends", by_language[language])
                self.assertIn("imports", by_language[language])
            self.assertIn("implements", by_language["java"])
            self.assertIn("instantiates", by_language["typescript"])

    def test_legacy_json_index_migrates_and_keeps_row_mapping(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "project"
            project.mkdir()
            (project / "demo.py").write_text("def first():\n return 1\n\ndef second():\n return 2\n", encoding="utf-8")
            repo = Repository(root / "db.sqlite3")
            version = ProjectService(repo, root / "storage").import_directory(project)
            chunks = repo.list_chunks(version.version_id)
            vectors = VectorService(root / "storage", repo)
            vectors.build_index(version.version_id, [
                EmbeddingResult(row["chunk_id"], row["chunk_hash"], vector, "test", 2)
                for row, vector in zip(chunks, ([1.0, 0.0], [0.0, 1.0]))], "test", 2)
            index = repo.find_ready_vector_index(version.version_id, "test", 2)
            legacy = Path(index["index_path"]).with_name("vectors.json")
            legacy.write_text(json.dumps({"dimensions": 2, "vectors": [[1, 0], [0, 1]]}), encoding="utf-8")
            repo.update_vector_index_path(index["index_id"], str(legacy))
            results = vectors.search(version.version_id, [0, 1], 2, "test", 2)
            self.assertEqual(results[0].chunk_id, chunks[1]["chunk_id"])
            migrated = repo.find_ready_vector_index(version.version_id, "test", 2)
            self.assertEqual(Path(migrated["index_path"]).suffix, ".npy")
            self.assertTrue(Path(migrated["index_path"]).with_name("metadata.json").exists())

    def test_answer_assessment_is_saved_atomically(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "project"
            project.mkdir()
            (project / "demo.py").write_text("def hello():\n return 1\n", encoding="utf-8")
            repo = Repository(root / "db.sqlite3")
            version = ProjectService(repo, root / "storage").import_directory(project)
            row = repo.list_chunks(version.version_id)[0]
            assessment = {"version_id": version.version_id, "score_mode": "full", "mode": "standard",
                          "query_plan": {"aspects": [{"aspect_id": "a1", "text": "函数位置", "weight": 1.0}]},
                          "retrieval_stats": {"total_chunks": 1}, "assessment_stats": {"evaluated": 1},
                          "reliability": {"score": .82, "level": "高", "aspects": [
                              {"aspect_id": "a1", "status": "covered", "missing_reason": ""}]},
                          "analyses": {row["chunk_id"]: {"evidence_score": .9, "evidence_role": "direct"}}}
            evidence = [{"number": 1, "chunk_id": row["chunk_id"], "path": row["relative_path"],
                         "start_line": row["start_line"], "end_line": row["end_line"]}]
            answer_id = repo.save_completed_answer("chat-1", version.project_id, "函数在哪里", "在 demo.py [1]",
                                                    evidence, .82, "高", "源码支持", "2026-01-01", assessment)
            self.assertEqual(repo.get_answer_assessment(answer_id)["reliability_score"], .82)
            with repo.connection() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM answer_aspects").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM evidence_assessments").fetchone()[0], 1)
                conn.execute("CREATE TRIGGER reject_aspect BEFORE INSERT ON answer_aspects "
                             "BEGIN SELECT RAISE(ABORT, 'reject'); END")
            with self.assertRaises(Exception):
                repo.save_completed_answer("chat-2", version.project_id, "再问", "回答 [1]",
                                           evidence, .82, "高", "源码支持", "2026-01-01", assessment)
            with repo.connection() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 2)

    def test_full_answer_pipeline_uses_verified_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "project"
            project.mkdir()
            (project / "demo.py").write_text("def first():\n return 1\n\ndef second():\n return first()\n", encoding="utf-8")
            repo = Repository(root / "db.sqlite3")
            version = ProjectService(repo, root / "storage").import_directory(project)
            chunks = repo.list_chunks(version.version_id)
            class Embedding:
                async def aembed_query(self, *_): return [1.0]
            class Vectors:
                def search(self, *_):
                    return [SimpleNamespace(chunk_id=row["chunk_id"], score=.9) for row in chunks]
            class Chat:
                async def json_completion(self, _system, payload, _config):
                    if "source_data_begin" in payload:
                        return {"items": [{"block_id": item["block_id"], "relevance": .9,
                            "direct_support": .9, "completeness": .9, "structural_consistency": .9,
                            "evidence_role": "direct", "supports_aspects": ["a1"], "display": True,
                            "reason": "直接实现", "evidence_points": ["函数声明"], "limitations": ""}
                            for item in payload["source_data_begin"]]}
                    if "evidence_summaries" in payload:
                        return {"aspects": [{"aspect_id": "a1", "status": "covered", "supporting_evidence": [1]}],
                                "claims": [{"status": "supported", "citations": [1]}],
                                "citation_checks": [{"citation": 1, "status": "valid"}],
                                "contradictions": []}
                    if "items" in payload:
                        return {"items": [{"block_id": item["block_id"], "rank": index + 1,
                                "evidence_role": "direct"} for index, item in enumerate(payload["items"])]}
                    return {"query_type": "explanation", "complexity": "low",
                            "aspects": [{"text": "两个函数的作用", "weight": 1}],
                            "symbol_hints": [], "path_hints": [], "sub_queries": ["两个函数的作用"]}
                async def astream_answer(self, *_):
                    yield "first 返回 1，second 调用 first。[1]"
            class Token:
                def check(self): pass
            config = {"api_key": "fake", "base_url": "https://example.invalid", "model": "test", "dimensions": 1}
            result = asyncio.run(answer(Embedding(), Vectors(), repo, Chat(), version.version_id,
                                        "两个函数的作用", config, config, Token(), lambda *_: None))
            self.assertEqual(result["score_mode"], "full")
            self.assertIsNotNone(result["reliability"])
            self.assertEqual(result["reliability"]["aspects"][0]["status"], "covered")
            self.assertEqual(len(result["evidence"]), 2)

    def test_numpy_fallback_search_handles_50000_rows(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "vectors.npy"
            matrix = np.lib.format.open_memmap(path, mode="w+", dtype="float32", shape=(50000, 8))
            matrix[:] = 0
            matrix[-1, 0] = 1
            matrix.flush()
            del matrix
            class Repo:
                def find_ready_vector_index(self, *_):
                    return {"index_id": "i", "index_path": str(path)}
                def embedding_by_row(self, _, row):
                    return {"chunk_id": str(row)}
            result = VectorService(Path(folder), Repo()).search("v", [1] + [0] * 7, 8, "m", 8)
            self.assertEqual(result[0].chunk_id, "49999")


if __name__ == "__main__":
    unittest.main()
