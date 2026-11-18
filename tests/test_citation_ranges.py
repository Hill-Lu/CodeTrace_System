import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.qa.assessment_service import answer_citation_numbers, citation_numbers, EvidenceAssessmentService
from app.qa.evidence_service import fallback_query_plan, calculate_reliability


class CitationRangeTests(unittest.TestCase):
    def test_equivalent_range_formats(self):
        for value in ("[1]–[6]", "[1]-[6]", "[1] — [6]", "[1–6]", "[1 - 6]",
                      "【1】—【6】", "[1][2][3][4][5][6]", "[1,2,3,4,5,6]"):
            with self.subTest(value=value):
                self.assertEqual(citation_numbers(value), list(range(1, 7)))
                self.assertEqual(answer_citation_numbers("依据所有证据（" + value + "）的路径。"), list(range(1, 7)))

    def test_invalid_ranges_and_plain_numbers(self):
        for text in ("第 1 到 6 行", "[6]–[1]", "[0]–[6]", "[1]–[999999]", "[hello]"):
            self.assertEqual(answer_citation_numbers(text), [])
        self.assertEqual(answer_citation_numbers("[1]–[3] 以及 [2][5]"), [1, 2, 3, 5])

    def verify(self, invalid=None, count=6):
        plan = fallback_query_plan("类在哪里")
        raw = {"aspects": [{"aspect_id": a.aspect_id, "status": "covered", "supporting_evidence": "[1]–[6]"}
                           for a in plan.aspects],
               "claims": [{"claim": "路径", "status": "supported", "citations": "[1]–[6]"}],
               "citation_checks": [{"citation": n, "status": "invalid" if n == invalid else "valid"}
                                   for n in range(1, 7)], "contradictions": []}
        chat = SimpleNamespace(json_completion=AsyncMock(return_value=raw))
        checked = asyncio.run(EvidenceAssessmentService(chat).verify_answer(
            "类在哪里", "依据所有证据（[1]–[6]）的路径。", plan,
            [{"number": n} for n in range(1, count + 1)], {}))
        return checked, calculate_reliability(plan, [{"evidence_score": .98}], checked)

    def test_range_no_longer_causes_false_zero_scores(self):
        checked, score = self.verify()
        self.assertTrue(all(item["status"] == "valid" for item in checked["citation_checks"]))
        self.assertEqual(score["coverage_score"], 1)
        self.assertEqual(score["grounded_claim_ratio"], 1)
        self.assertEqual(score["citation_accuracy"], 1)
        self.assertAlmostEqual(score["score"], .992)
        self.assertEqual(score["aspects"][0]["supporting_evidence"], list(range(1, 7)))

    def test_invalid_or_nonexistent_evidence_is_still_rejected(self):
        for kwargs in ({"invalid": 4}, {"count": 5}):
            checked, score = self.verify(**kwargs)
            self.assertEqual(score["coverage_score"], 0)
            self.assertEqual(score["grounded_claim_ratio"], 0)
            self.assertEqual(checked["claims"][0]["status"], "unsupported")
