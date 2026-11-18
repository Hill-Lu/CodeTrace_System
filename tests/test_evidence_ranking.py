from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.qa.chat_service import ChatService, build_evidence_context
from app.models import SearchResult, STRUCTURED_CHUNK_MODE
from app.workflows import _normalized_vector_score, answer, search


class EvidenceRankingTests(unittest.TestCase):
    def _search_fixtures(self, analysis):
        rows = [{
            "chunk_id": "a", "relative_path": "main.py", "symbol_name": "run", "parent_symbol": None,
            "parse_mode": STRUCTURED_CHUNK_MODE,
            "start_line": 1, "end_line": 2, "node_type": "function", "content": "def run(): pass",
        }]

        class Token:
            def check(self):
                return None

        class Embedding:
            async def aembed_query(self, *args):
                return [1.0]

        class Vectors:
            def search(self, *args):
                return [SearchResult("a", 0.8, 0)]

        class Repository:
            def list_chunks_by_ids(self, version_id, chunk_ids):
                return rows

        class Chat:
            async def json_completion(self, *args):
                return {"items": analysis}

        config = {"api_key": "k", "base_url": "https://example.invalid", "model": "chat", "dimensions": 1}
        return Embedding(), Vectors(), Repository(), Chat(), config, Token()

    def test_search_uses_multidimensional_support(self):
        fixtures = self._search_fixtures([{"block_id": "a", "relevance": .9, "direct_support": .9, "completeness": .9, "structural_consistency": .9, "display": True}])

        import asyncio
        payload = asyncio.run(search(fixtures[0], fixtures[1], fixtures[2], "v1", "问题",
                                     fixtures[4], fixtures[5], fixtures[3], fixtures[4]))
        self.assertEqual(payload["score_mode"], "full")
        self.assertAlmostEqual(payload["confidence_scores"]["a"], .95 * .9 + .05)

    def test_search_ai_failure_uses_raw_vector_confidence(self):
        fixtures = self._search_fixtures([])

        import asyncio
        payload = asyncio.run(search(fixtures[0], fixtures[1], fixtures[2], "v1", "问题",
                                     fixtures[4], fixtures[5], fixtures[3], fixtures[4]))
        self.assertEqual(payload["score_mode"], "vector_fallback")
        self.assertEqual(payload["confidence_scores"], {})
        self.assertAlmostEqual(payload["scores"]["a"], 0.9)

    def test_vector_score_is_normalized_to_zero_one(self):
        self.assertEqual(_normalized_vector_score(-1), 0.0)
        self.assertEqual(_normalized_vector_score(1), 1.0)
        self.assertEqual(_normalized_vector_score(1.4), 1.0)

    def test_ai_response_rejects_unknown_and_duplicate_blocks(self):
        parsed = ChatService._parse_analysis(
            '{"items":['
            '{"block_id":"a","ai_score":0.9,"display":true,"reason":"直接实现"},'
            '{"block_id":"a","ai_score":0.8},'
            '{"block_id":"unknown","ai_score":1.0}'
            ']}', {"a", "b"})
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["block_id"], "a")

    def test_ai_response_maps_numbered_evidence_alias(self):
        parsed = ChatService._parse_analysis(
            '{"items":[{"block_id":"[证据 1]","ai_score":0.9,"display":true}]}',
            {"chunk-a"}, {"[证据 1]": "chunk-a"},
        )
        self.assertEqual(parsed[0]["block_id"], "chunk-a")

    def test_evidence_context_exposes_vector_and_final_explanation(self):
        row = {"chunk_id": "a", "relative_path": "main.py", "symbol_name": "run",
               "start_line": 1, "end_line": 2, "node_type": "function", "content": "def run(): pass"}
        context, evidence = build_evidence_context(
            [row], {"a": 0.4}, analyses={"a": {
                "ai_score": 0.9, "final_score": 0.75,
                "reason": "直接调用目标接口", "source_block_ids": ["a"],
            }})
        self.assertIn("block_id=a", context)
        self.assertIn("vector_similarity=0.4000", context)
        self.assertEqual(evidence[0]["final_score"], 0.75)
        self.assertEqual(evidence[0]["reason"], "直接调用目标接口")

    def test_empty_ai_analysis_falls_back_to_vector_candidates(self):
        """AI 评分为空时不能把正常的向量候选误判为零证据。"""
        rows = [{
            "chunk_id": "a", "relative_path": "controller.java", "symbol_name": "AbsenceController",
            "start_line": 10, "end_line": 20, "node_type": "class", "content": "class AbsenceController {}",
        }]

        class Token:
            cancelled = False

            def check(self):
                return None

        class Embedding:
            async def aembed_query(self, *args):
                return [1.0]

        class Vectors:
            def search(self, *args):
                return [SearchResult("a", 0.85, 0)]

        class Repository:
            def list_chunks_by_ids(self, version_id, chunk_ids):
                return rows

        class Chat:
            async def analyze_evidence(self, *args):
                return []

            async def astream_answer(self, *args):
                yield "这是基于代码证据生成的回答。"

        emitted = []

        async def run():
            return await answer(
                Embedding(), Vectors(), Repository(), Chat(), "version-1", "AbsenceController 做什么？",
                {"api_key": "k", "base_url": "https://example.invalid", "model": "embedding", "dimensions": 1},
                {"api_key": "k", "base_url": "https://example.invalid", "model": "chat"},
                Token(), lambda kind, value: emitted.append((kind, value)),
            )

        import asyncio
        payload = asyncio.run(run())
        self.assertFalse(payload["ai_available"])
        self.assertGreater(payload["average_score"], 0.8)
        self.assertEqual(len(payload["evidence"]), 1)
        self.assertNotIn("不足以可靠回答", payload["answer"])
        self.assertTrue(payload["ai_fallback_reason"])


if __name__ == "__main__":
    unittest.main()
