"""Offline diagnostics persistence and redaction regression tests."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.qa.assessment_service import EvidenceAssessmentService
from app.storage.database import Repository
from app.qa.evidence_service import fallback_query_plan
from app.models import STRUCTURED_CHUNK_MODE
from app.runtime.task_control import TaskCancelled, CancellationToken


CONFIG = {"api_key": "SECRET-DO-NOT-STORE", "base_url": "https://private.invalid/v1", "model": "test-model"}


def rows(count):
    return [{"chunk_id": str(i), "relative_path": f"f{i}.py", "symbol_name": "f",
             "parent_symbol": None, "node_type": "function", "parse_mode": STRUCTURED_CHUNK_MODE,
             "start_line": 1, "end_line": 2, "content": "def f(): pass"} for i in range(count)]


def item(key):
    return {"block_id": key, "relevance": .9, "direct_support": .9,
            "completeness": .9, "structural_consistency": .9,
            "evidence_role": "direct", "display": True, "supports_aspects": [], "evidence_points": []}


class AssessmentFailureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Repository(Path(self.temp.name) / "test.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def run_assessment(self, response=None, exception=None, count=2):
        chat = SimpleNamespace(json_completion=AsyncMock(return_value=response, side_effect=exception))
        service = EvidenceAssessmentService(chat, self.repo, version_id="version-test", source="search")
        return asyncio.run(service.assess_batches("函数在哪里", fallback_query_plan("函数在哪里"), rows(count), CONFIG))

    def test_request_errors_are_saved_for_every_candidate(self):
        for exception, code in ((TimeoutError("SECRET-DO-NOT-STORE"), "timeout"),
                                (ConnectionError("https://private.invalid/v1"), "connection_error"),
                                (RuntimeError("SECRET-DO-NOT-STORE"), "request_error")):
            _, stats = self.run_assessment(exception=exception)
            records = self.repo.list_assessment_failures(run_id=stats["run_id"])
            self.assertEqual(stats["failed"], 2)
            self.assertEqual({r["chunk_id"] for r in records}, {"0", "1"})
            self.assertTrue(all(r["reason_code"] == code for r in records))
            text = json.dumps([dict(r) for r in records])
            self.assertNotIn("SECRET-DO-NOT-STORE", text)
            self.assertNotIn("private.invalid", text)

    def test_http_status_is_retained_without_error_body(self):
        for status, code in ((429, "rate_limited"), (401, "authentication_failed"),
                             (403, "authentication_failed"), (500, "http_error")):
            exception = RuntimeError("SECRET-DO-NOT-STORE")
            exception.status_code = status
            _, stats = self.run_assessment(exception=exception)
            records = self.repo.list_assessment_failures(run_id=stats["run_id"])
            self.assertEqual(records[0]["http_status"], status)
            self.assertEqual(records[0]["reason_code"], code)

    def test_response_errors(self):
        for response, code in (("", "empty_response"), ("{bad SECRET-DO-NOT-STORE", "invalid_json"),
                               (7, "invalid_root"), ({}, "invalid_items"), ({"items": {}}, "invalid_items")):
            _, stats = self.run_assessment(response)
            records = self.repo.list_assessment_failures(run_id=stats["run_id"])
            self.assertEqual(len(records), 2)
            self.assertEqual(records[0]["reason_code"], code)
            self.assertNotIn("SECRET-DO-NOT-STORE", str([dict(r) for r in records]))

    def test_mixed_valid_invalid_and_missing_candidates(self):
        missing = item("1"); del missing["completeness"]
        ranged = {**item("2"), "relevance": 2, "direct_support": float("nan")}
        typed = {**item("3"), "relevance": {}, "evidence_points": "SECRET-DO-NOT-STORE"}
        assessed, stats = self.run_assessment({"items": [item("0"), missing, ranged, typed,
                                                       {"block_id": "FORGED-SECRET-ID"}, [], {"block_id": []}]}, count=5)
        self.assertEqual(set(assessed), {"0"})
        self.assertEqual(stats["failed"], 4)
        records = self.repo.list_assessment_failures(run_id=stats["run_id"])
        self.assertEqual([r["chunk_id"] for r in records if r["reason_code"] == "missing_assessment"], ["4"])
        self.assertTrue({"missing_score", "score_range", "score_type", "array_type", "unknown_block_id", "invalid_item"}
                        <= {r["reason_code"] for r in records})
        self.assertNotIn("FORGED-SECRET-ID", str([dict(r) for r in records]))
        self.assertNotIn("SECRET-DO-NOT-STORE", str([dict(r) for r in records]))

    def test_overflow_retry_success_does_not_count_as_failed(self):
        async def response(_system, payload, _config):
            batch = payload["source_data_begin"]
            if len(batch) > 1:
                raise RuntimeError("maximum context length exceeded SECRET-DO-NOT-STORE")
            return {"items": [item(batch[0]["block_id"])]}
        assessed, stats = self.run_assessment(exception=response, count=3)
        self.assertEqual(len(assessed), 3)
        self.assertEqual(stats["failed"], 0)
        records = self.repo.list_assessment_failures(run_id=stats["run_id"])
        self.assertTrue(records)
        self.assertTrue(all(r["stage"] == "retry" for r in records))

    def test_cancel_preserves_previous_batch_and_does_not_mark_unexecuted(self):
        for cancellation in (TaskCancelled("cancelled"), asyncio.CancelledError()):
            chat = SimpleNamespace(json_completion=AsyncMock(side_effect=[TimeoutError(), cancellation]))
            service = EvidenceAssessmentService(chat, self.repo, version_id="v")
            with self.assertRaises(type(cancellation)):
                asyncio.run(service.assess_batches("问题", fallback_query_plan("问题"), rows(8), CONFIG))
        records = self.repo.list_assessment_failures(version_id="v")
        self.assertEqual(len(records), 12)
        self.assertEqual({r["chunk_id"] for r in records}, {str(i) for i in range(6)})

    def test_database_failure_does_not_discard_successful_results(self):
        with patch.object(self.repo, "save_assessment_failures", side_effect=RuntimeError("SECRET-DO-NOT-STORE")), \
                self.assertLogs("app.qa.assessment_service", level="ERROR") as logs:
            assessed, stats = self.run_assessment({"items": [item("0")]})
        self.assertEqual(set(assessed), {"0"})
        self.assertEqual(stats["failed"], 1)
        self.assertNotIn("SECRET-DO-NOT-STORE", str(logs.output))

    def test_events_do_not_inflate_failure_count(self):
        invalid = {**item("0"), "completeness": -1}
        assessed, stats = self.run_assessment({"items": [invalid, item("0"), item("1")]})
        self.assertEqual(len(assessed), 2)
        self.assertEqual(stats["failed"], 0)
        self.assertEqual(len(self.repo.list_assessment_failures(run_id=stats["run_id"])), 1)

    def test_cancel_before_request_creates_no_failure(self):
        token = CancellationToken()
        token.cancel()
        chat = SimpleNamespace(json_completion=AsyncMock())
        with self.assertRaises(TaskCancelled):
            asyncio.run(EvidenceAssessmentService(chat, self.repo).assess_batches(
                "问题", fallback_query_plan("问题"), rows(2), CONFIG, token))
        chat.json_completion.assert_not_called()
        self.assertEqual(self.repo.list_assessment_failures(), [])

    def test_upgrade_creates_table_without_losing_existing_data(self):
        self.repo.create_project("p", "demo", "directory", "demo", "now")
        with self.repo.connection() as conn:
            conn.execute("DROP TABLE assessment_failures")
        upgraded = Repository(self.repo.db_path)
        self.assertEqual(upgraded.list_assessment_failures(), [])
        with upgraded.connection() as conn:
            self.assertEqual(conn.execute("SELECT name FROM projects WHERE project_id='p'").fetchone()[0], "demo")

    def test_all_candidates_including_irrelevant_are_evaluated_without_supplement(self):
        calls = []
        async def response(system, payload, config):
            calls.append(payload)
            self.assertIn("不允许只返回相关候选", system)
            self.assertEqual(payload["candidate_count"], len(payload["expected_block_ids"]))
            return {"items": [{**item(key), **({"evidence_role": "irrelevant", "display": False}
                            if int(key) >= 6 else {})} for key in payload["expected_block_ids"]]}
        assessed, stats = self.run_assessment(exception=response, count=14)
        self.assertEqual(len(calls), 3)
        self.assertEqual((stats["evaluated"], stats["failed"], stats["supplement_batches"]), (14, 0, 0))
        from app.workflows import _select_evidence
        selected = _select_evidence(rows(14), assessed, {}, fallback_query_plan("函数在哪里"), "standard", True)
        self.assertEqual({r["chunk_id"] for r in selected}, {str(i) for i in range(6)})

    def test_supplement_only_missing_preserves_success_and_invalid_is_not_retried(self):
        calls = []
        async def response(system, payload, config):
            calls.append(payload)
            if len(calls) == 1:
                return {"items": [item("0"), {**item("1"), "completeness": "bad"}]}
            self.assertEqual(payload["expected_block_ids"], ["2", "3"])
            self.assertEqual(payload["aspects"], calls[0]["aspects"])
            self.assertEqual(payload["question"], calls[0]["question"])
            return {"items": [{**item("0"), "relevance": 0}, item("2"), item("3")]}
        assessed, stats = self.run_assessment(exception=response, count=4)
        self.assertEqual(len(calls), 2)
        self.assertEqual(assessed["0"]["relevance"], .9)
        self.assertNotIn("1", assessed)
        self.assertEqual((stats["evaluated"], stats["failed"], stats["supplement_recovered"]), (3, 1, 2))
        events = self.repo.list_assessment_failures(run_id=stats["run_id"])
        self.assertEqual(sum(r["stage"] == "recovery" for r in events), 2)
        self.assertTrue(any(r["batch_id"] == "1.supplement" for r in events))

    def test_supplement_failure_and_still_missing_are_bounded(self):
        for second in ({"items": []}, TimeoutError("fake-secret")):
            chat = SimpleNamespace(json_completion=AsyncMock(side_effect=[{"items": [item("0")]}, second]))
            service = EvidenceAssessmentService(chat, self.repo)
            assessed, stats = asyncio.run(service.assess_batches("问题", fallback_query_plan("问题"), rows(2), CONFIG))
            self.assertEqual(chat.json_completion.await_count, 2)
            self.assertEqual(set(assessed), {"0"})
            self.assertEqual((stats["failed"], stats["supplement_batches"], stats["supplement_recovered"]), (1, 1, 0))

    def test_supplement_overflow_split_does_not_restart_supplement(self):
        calls = []
        async def response(system, payload, config):
            calls.append(payload)
            if not payload["supplement"]:
                return {"items": []}
            if payload["candidate_count"] > 1:
                raise RuntimeError("maximum context length exceeded")
            key = payload["expected_block_ids"][0]
            return {"items": [item(key)] if key == "0" else []}
        assessed, stats = self.run_assessment(exception=response, count=2)
        self.assertEqual(len(calls), 4)
        self.assertEqual(set(assessed), {"0"})
        self.assertEqual((stats["failed"], stats["supplement_batches"], stats["supplement_recovered"]), (1, 1, 1))

    def test_cancel_before_supplement_keeps_event_without_second_request(self):
        token = CancellationToken()
        async def response(*args):
            token.cancel()
            return {"items": [item("0")]}
        chat = SimpleNamespace(json_completion=AsyncMock(side_effect=response))
        service = EvidenceAssessmentService(chat, self.repo)
        with self.assertRaises(TaskCancelled):
            asyncio.run(service.assess_batches("问题", fallback_query_plan("问题"), rows(2), CONFIG, token))
        self.assertEqual(chat.json_completion.await_count, 1)
        self.assertEqual([r["reason_code"] for r in self.repo.list_assessment_failures()], ["supplement_requested"])

    def test_duplicate_success_does_not_overwrite_first_score(self):
        assessed, stats = self.run_assessment({"items": [item("0"), {**item("0"), "relevance": 0}, item("1")]})
        self.assertEqual(assessed["0"]["relevance"], .9)
        self.assertEqual(stats["failed"], 0)
        self.assertEqual(stats["supplement_batches"], 0)

    def test_search_and_answer_workflows_preserve_supplement_stats(self):
        from app import workflows
        from app.retrieval.retrieval_service import RetrievalService
        candidates = rows(2)
        retrieval = {"rows": candidates, "scores": {"0": .8, "1": .7},
                     "stats": {"total_chunks": 2}, "sources": {}}
        async def stream(*args):
            yield "回答 [1]"
        for source in ("search", "answer"):
            chat = SimpleNamespace(json_completion=AsyncMock(side_effect=[
                {"items": [item("0")]}, {"items": [{**item("1"), "evidence_role": "irrelevant", "display": False}]}]),
                astream_answer=stream)
            with patch.object(RetrievalService, "retrieve", AsyncMock(return_value=retrieval)), \
                    patch.object(EvidenceAssessmentService, "plan", AsyncMock(return_value=fallback_query_plan("问题"))), \
                    patch.object(EvidenceAssessmentService, "calibrate", AsyncMock(side_effect=ValueError("offline"))), \
                    patch.object(EvidenceAssessmentService, "verify_answer", AsyncMock(side_effect=ValueError("offline"))):
                if source == "search":
                    result = asyncio.run(workflows.search(None, None, self.repo, "v", "问题", CONFIG,
                                         CancellationToken(), chat=chat, chat_config=CONFIG))
                else:
                    result = asyncio.run(workflows.answer(None, None, self.repo, chat, "v", "问题", CONFIG,
                                         CONFIG, CancellationToken(), lambda *args: None))
                    self.assertEqual([r["chunk_id"] for r in result["evidence"]], ["0"])
            stats = result["assessment_stats"]
            self.assertEqual((stats["evaluated"], stats["failed"], stats["supplement_recovered"]), (2, 0, 1))
            self.assertTrue(all(r["source"] == source for r in self.repo.list_assessment_failures(run_id=stats["run_id"])))

    def test_restart_answer_link_and_no_dependency_on_answer_save(self):
        _, stats = self.run_assessment({"items": []})
        reopened = Repository(self.repo.db_path)
        self.assertEqual(len(reopened.list_assessment_failures(run_id=stats["run_id"], version_id="version-test")), 4)
        answer_id = reopened.save_completed_answer("conversation", "project", "question", "answer", [],
                    None, "待核验", "", "now", assessment={"assessment_stats": stats})
        record = reopened.get_answer_assessment(answer_id)
        self.assertEqual(json.loads(record["details_json"])["assessment_stats"]["run_id"], stats["run_id"])
        with reopened.connection() as conn:
            conn.execute("DELETE FROM messages")
        self.assertEqual(len(reopened.list_assessment_failures(run_id=stats["run_id"])), 4)
        self.assertEqual(reopened.list_assessment_failures(run_id="old-no-diagnostics"), [])
