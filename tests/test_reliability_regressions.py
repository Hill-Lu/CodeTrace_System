"""评分边界、分批降级、候选约束与每条回答的证据归属回归测试。"""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
from app.assessment_service import EvidenceAssessmentService
from app.evidence_service import calculate_reliability, fallback_query_plan
from app.database import Repository
from app.project_service import ProjectService
from app.retrieval_service import RetrievalService
from ui.chat_panel import ChatPanel

CONFIG = {"api_key": "fake", "base_url": "https://example.invalid", "model": "test", "dimensions": 1}

def rows(count):
    return [{"chunk_id": str(i), "relative_path": f"f{i}.py", "symbol_name": f"f{i}",
             "parent_symbol": None, "node_type": "function", "parse_mode": "ast", "chunk_hash": str(i),
             "start_line": 1, "end_line": 2, "content": "def run(): pass"} for i in range(count)]

def assessment(item):
    return {"block_id": item["block_id"], "relevance": .9, "direct_support": .9,
            "completeness": .9, "structural_consistency": .9, "display": True,
            "evidence_role": "direct", "supports_aspects": ["a1"]}

class ReliabilityRegressions(unittest.TestCase):
    def test_duplicate_aspects_cannot_inflate_score(self):
        with self.assertRaises(ValueError):
            calculate_reliability(fallback_query_plan("位置"), [{"evidence_score": .9}],
                {"aspects": [{"aspect_id": "a1", "status": "covered"}] * 2})

    def test_unbacked_claim_and_nonexistent_reference_are_rejected(self):
        class Chat:
            async def json_completion(self, *args):
                return {"aspects": [{"aspect_id": "a1", "status": "covered", "supporting_evidence": [999]}],
                        "claims": [{"claim": "断言", "status": "supported", "citations": []}],
                        "citation_checks": [{"citation": 999, "status": "valid"}], "contradictions": []}
        result = asyncio.run(EvidenceAssessmentService(Chat()).verify_answer(
            "位置", "答案 [999]", fallback_query_plan("位置"), [{"number": 1}], CONFIG))
        self.assertEqual(result["claims"][0]["status"], "unsupported")
        self.assertEqual(result["aspects"][0]["status"], "not_verifiable")
        self.assertEqual(result["citation_checks"][0]["status"], "invalid")

    def test_string_and_bracket_citations_preserve_verified_answer_status(self):
        class Chat:
            async def json_completion(self, *args):
                return {"aspects": [{"aspect_id": "a1", "status": "covered", "supporting_evidence": ["[1]", "2"]}],
                        "claims": [{"status": "supported", "citations": ["1", "[2]"]}],
                        "citation_checks": [{"citation": "[1]", "status": "valid"}, {"citation": "2", "status": "valid"}], "contradictions": []}
        result = asyncio.run(EvidenceAssessmentService(Chat()).verify_answer(
            "位置", "说明 [1, 2]", fallback_query_plan("位置"), [{"number": 1}, {"number": 2}], CONFIG))
        self.assertEqual(result["aspects"][0]["status"], "covered")
        self.assertEqual(result["aspects"][0]["supporting_evidence"], [1, 2])
        self.assertEqual(result["claims"][0]["status"], "supported")

    def test_answer_status_is_separate_from_unverified_evidence(self):
        class Chat:
            async def json_completion(self, *args):
                return {"aspects": [{"aspect_id": "a1", "status": "partial", "supporting_evidence": [], "missing_reason": "尚缺少异常处理解释"}],
                        "claims": [], "citation_checks": [], "contradictions": []}
        data = asyncio.run(EvidenceAssessmentService(Chat()).verify_answer(
            "位置", "解释了一部分", fallback_query_plan("位置"), [{"number": 1}], CONFIG))
        result = calculate_reliability(fallback_query_plan("位置"), [], data)
        self.assertEqual(result["aspects"][0]["answer_status"], "partial")
        self.assertEqual(result["aspects"][0]["evidence_status"], "insufficient")
        self.assertEqual(result["coverage_score"], 0)
        self.assertIn("尚缺少", result["aspects"][0]["missing_reason"])

    def test_failed_middle_batch_keeps_other_batches(self):
        class Chat:
            async def json_completion(self, _, payload, config):
                batch = payload["source_data_begin"]
                if batch[0]["block_id"] == "6":
                    raise TimeoutError("test")
                return {"items": [assessment(item) for item in batch]}
        result, stats = asyncio.run(EvidenceAssessmentService(Chat()).assess_batches(
            "问题", fallback_query_plan("问题"), rows(13), CONFIG))
        self.assertEqual(set(result), {"0", "1", "2", "3", "4", "5", "12"})
        self.assertEqual(stats["evaluated"], 7)
        self.assertEqual(stats["failed"], 6)

    def test_single_evidence_is_compressed_after_batch_splits(self):
        class Chat:
            async def json_completion(self, _, payload, config):
                batch = payload["source_data_begin"]
                if len(batch) > 1 or len(batch[0]["content"]) > 1500:
                    raise RuntimeError("context length exceeded")
                return {"items": [assessment(item) for item in batch]}
        source = rows(6)
        for row in source:
            row["content"] = "a" * 2000
        result, stats = asyncio.run(EvidenceAssessmentService(Chat()).assess_batches(
            "问题", fallback_query_plan("问题"), source, CONFIG))
        self.assertEqual(len(result), 6)
        self.assertEqual(stats["failed"], 0)
        self.assertTrue(all(item["truncated"] for item in result.values()))

    def test_external_member_does_not_bind_local_function(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); src = root / "src"; src.mkdir()
            (src / "a.py").write_text("def save():\n return 1\n\ndef run(remote):\n remote.save()\n", encoding="utf-8")
            repo = Repository(root / "db.sqlite3")
            ProjectService(repo, root / "storage").import_directory(src)
            with repo.connection() as conn:
                relation = conn.execute("SELECT target_chunk_id FROM symbol_relations WHERE relation_type='calls'").fetchone()
            self.assertIsNone(relation[0])

    def test_exact_candidates_do_not_bypass_file_cap_or_hash_dedup(self):
        source = rows(20)
        for row in source[:12]: row["relative_path"] = "same.py"
        source[13]["chunk_hash"] = source[12]["chunk_hash"]
        class Repo:
            def count_chunks(self, _): return 20
            def list_chunks_by_ids(self, _, ids): return [r for r in source if r["chunk_id"] in ids]
            def find_chunks_by_symbols(self, *args): return source[:12]
        class Embedding:
            async def aembed_query(self, *args): return [1.0]
        class Vectors:
            def search(self, *args): return [SimpleNamespace(chunk_id=r["chunk_id"], score=.8) for r in source]
        plan = fallback_query_plan("方法")
        plan.symbol_hints = [r["symbol_name"] for r in source[:12]]
        selected = asyncio.run(RetrievalService(Repo(), Vectors(), Embedding()).retrieve(
            "v", "方法", "deep", CONFIG, plan))["rows"]
        self.assertLessEqual(sum(r["relative_path"] == "same.py" for r in selected), 6)
        self.assertEqual(len({r["chunk_hash"] for r in selected}), len(selected))

    def test_coverage_ui_is_explicit_and_navigation_belongs_to_answer(self):
        app = QApplication.instance() or QApplication([])
        panel = ChatPanel()
        result = {"score": .75, "level": "中", "evidence_support": .9, "coverage_score": .5,
                  "grounded_claim_ratio": 1, "citation_accuracy": 1, "contradiction_penalty": 0,
                  "contradictions": [], "aspects": [
                      {"text": "文件位置", "status": "covered", "supporting_evidence": [1]},
                      {"text": "异常处理", "status": "partial", "supporting_evidence": [1], "missing_reason": "缺少服务层"},
                      {"text": "权限校验", "status": "missing", "supporting_evidence": []},
                      {"text": "全局配置", "status": "not_verifiable", "supporting_evidence": []}]}
        emitted = []
        panel.evidence_activated.connect(emitted.append)
        for name in ("old.py", "new.py"):
            panel.add_assistant("回答")
            panel.add_reliability(result, {"final_evidence": 1}, "full", "问题", [{
                "number": 1, "path": name, "symbol": "run", "absolute_path": name,
                "start_line": 1, "end_line": 2, "evidence_role": "direct", "reason": "函数声明"}])
        buttons = [button for button in panel.findChildren(QPushButton) if button.text() == "定位本回答的直接证据"]
        buttons[0].click()
        self.assertEqual(emitted[-1]["path"], "old.py")
        labels = " ".join(label.text() for label in panel.findChildren(QLabel))
        for text in ("已解答 1 个", "部分解答 1 个", "要点 1 · 文件位置", "要点 2 · 异常处理", "缺少服务层", "依据 [1]"):
            self.assertIn(text, labels)
        titles = [label.text() for label in panel.findChildren(QLabel) if label.text().startswith("要点 ")]
        self.assertLess(titles.index("要点 4 · 全局配置"), titles.index("要点 3 · 权限校验"))
        panel.close()

if __name__ == "__main__": unittest.main()
