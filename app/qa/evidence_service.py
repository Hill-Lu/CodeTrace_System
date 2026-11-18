"""问题规划、证据片段、多维评分和回答可靠度的纯逻辑。"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.models import STRUCTURED_CHUNK_MODE


@dataclass
class QuestionAspect:
    aspect_id: str
    text: str
    weight: float


@dataclass
class QueryPlan:
    query_type: str
    complexity: str
    aspects: list[QuestionAspect]
    symbol_hints: list[str] = field(default_factory=list)
    path_hints: list[str] = field(default_factory=list)
    sub_queries: list[str] = field(default_factory=list)


@dataclass
class EvidenceExcerpt:
    chunk_id: str
    content: str
    original_start_line: int
    original_end_line: int
    excerpt_start_line: int
    excerpt_end_line: int
    truncated: bool


@dataclass
class RetrievalStats:
    total_chunks: int
    vector_initial: int = 0
    exact_matches: int = 0
    relation_added: int = 0
    after_dedup: int = 0
    final_evidence: int = 0


@dataclass
class EvidenceAssessment:
    block_id: str
    relevance: float
    direct_support: float
    completeness: float
    structural_consistency: float
    evidence_role: str
    supports_aspects: list[str]
    evidence_score: float
    reason: str = ""
    limitations: str = ""


@dataclass
class CoverageAssessment:
    aspects: list[dict]
    claims: list[dict]
    citation_checks: list[dict]
    contradictions: list[dict]


@dataclass
class AnswerAssessment:
    reliability_score: float | None
    reliability_level: str
    coverage: CoverageAssessment | None
    score_mode: str


@dataclass
class ModelRuntimeProfile:
    connection_hash: str
    model: str
    successful_batch_budget: int
    last_overflow_at: str | None = None
    last_success_at: str | None = None


def estimate_tokens(text: str) -> int:
    """保守估算；真实服务商的 tokenizer 仍以接口返回为准。"""
    return max(1, math.ceil(len(text) / 2))


def candidate_count(total: int, mode: str = "standard") -> int:
    if total <= 8:
        return max(0, total)
    if mode == "standard":
        return min(total, 16 if total <= 100 else 24 if total <= 1000 else 32)
    return min(total, 24 if total <= 100 else 40 if total <= 1000 else 64)


def fallback_query_plan(question: str) -> QueryPlan:
    """AI 规划失败时仍保留明确、可检索的原问题。"""
    symbols = list(dict.fromkeys(re.findall(r"\b[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*\b", question)))[:8]
    paths = list(dict.fromkeys(re.findall(r"[\w./\\-]+\.(?:py|java|js|jsx|ts|tsx)\b", question, re.I)))[:5]
    aspects = [QuestionAspect("a1", question.strip(), 1.0)]
    query_type = "call_chain" if any(word in question for word in ("调用链", "调用了", "流程")) else "general"
    return QueryPlan(query_type, "medium", aspects, symbols, paths, [question.strip()])


def normalize_query_plan(data: dict[str, Any], question: str) -> QueryPlan:
    if not isinstance(data, dict):
        raise ValueError("问题规划格式错误")
    allowed = {"location", "explanation", "call_chain", "bug", "architecture", "general"}
    raw_aspects = data.get("aspects")
    if not isinstance(raw_aspects, list) or not raw_aspects:
        raise ValueError("问题规划缺少关注点")
    aspects = []
    for index, item in enumerate(raw_aspects[:8], 1):
        if not isinstance(item, dict) or not str(item.get("text", "")).strip():
            raise ValueError("问题关注点格式错误")
        weight = float(item.get("weight", 1.0))
        if not math.isfinite(weight) or weight < 0:
            raise ValueError("问题关注点权重无效")
        aspects.append(QuestionAspect(f"a{index}", str(item["text"]).strip()[:240], weight))
    total = sum(item.weight for item in aspects)
    if total <= 0:
        raise ValueError("问题关注点权重无效")
    for item in aspects:
        item.weight /= total
    def strings(key: str, limit: int) -> list[str]:
        value = data.get(key, [])
        return [str(item).strip()[:240] for item in value[:limit] if str(item).strip()] if isinstance(value, list) else []
    queries = list(dict.fromkeys([question.strip(), *strings("sub_queries", 4)]))
    return QueryPlan(data.get("query_type") if data.get("query_type") in allowed else "general",
                     data.get("complexity") if data.get("complexity") in {"low", "medium", "high"} else "medium",
                     aspects, strings("symbol_hints", 8), strings("path_hints", 5), queries)


def make_excerpt(row: Any, question: str, max_tokens: int = 3000) -> EvidenceExcerpt:
    """保留代码真实行号；片段不足以代表完整类时标记截断。"""
    value = dict(row)
    content = value["content"] or ""
    start = int(value["start_line"])
    end = int(value["end_line"])
    if estimate_tokens(content) <= max_tokens:
        return EvidenceExcerpt(value["chunk_id"], content, start, end, start, end, False)
    lines = content.splitlines()
    hints = [item.lower() for item in re.findall(r"[A-Za-z_$][\w$]{2,}", question)[:12]]
    matches = [index for index, line in enumerate(lines) if any(hint in line.lower() for hint in hints)]
    chosen = {0, 1, 2}
    for index in matches[:12]:
        chosen.update(range(max(0, index - 2), min(len(lines), index + 4)))
    if len(chosen) < 12:
        chosen.update(range(min(12, len(lines))))
    selected = []
    for index in sorted(chosen):
        line = f"{start + index}: {lines[index]}"
        if estimate_tokens("\n".join(selected + [line])) > max_tokens:
            break
        selected.append(line)
    if not selected:
        selected = [f"{start}: {lines[0][:max_tokens * 2]}"]
    first = int(selected[0].split(":", 1)[0])
    last = int(selected[-1].split(":", 1)[0])
    return EvidenceExcerpt(value["chunk_id"], "\n".join(selected), start, end, first, last, True)


def evidence_score(assessment: dict[str, Any], parse_mode: str, truncated: bool) -> float:
    weights = {"relevance": .25, "direct_support": .35, "completeness": .20,
               "structural_consistency": .15}
    result = 0.05 * (1.0 if parse_mode == STRUCTURED_CHUNK_MODE else .65)
    for key, weight in weights.items():
        value = float(assessment[key])
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f"证据评分 {key} 必须在 0 到 1 之间")
        result += value * weight
    return max(0.0, min(1.0, result * (.90 if truncated else 1.0)))


STATUS_VALUE = {"covered": 1.0, "partial": .5, "missing": 0.0, "not_verifiable": 0.0}


def calculate_reliability(plan: QueryPlan, assessments: list[dict], verification: dict) -> dict:
    """模型只报告可核对明细；所有比率和最终分由程序计算。"""
    by_aspect = {item.aspect_id: item for item in plan.aspects}
    coverage_rows = []
    seen_ids = set()
    for item in verification.get("aspects", []):
        aspect = by_aspect.get(item.get("aspect_id"))
        if aspect is None:
            continue
        if aspect.aspect_id in seen_ids:
            raise ValueError("核验返回重复的问题要点")
        seen_ids.add(aspect.aspect_id)
        status = item.get("status")
        if status not in STATUS_VALUE:
            raise ValueError("问题覆盖状态无效")
        coverage_rows.append({"aspect_id": aspect.aspect_id, "text": aspect.text, "status": status,
                              "answer_status": item.get("answer_status", status),
                              "evidence_status": item.get("evidence_status", "verified" if status in {"covered", "partial"} else "insufficient"),
                              "evidence_warning": item.get("evidence_warning", ""),
                              "supporting_evidence": item.get("supporting_evidence", []),
                              "missing_reason": str(item.get("missing_reason", ""))})
    seen = {item["aspect_id"] for item in coverage_rows}
    coverage_rows.extend({"aspect_id": item.aspect_id, "text": item.text, "status": "missing",
                          "supporting_evidence": [], "missing_reason": "核验未覆盖该问题要点"}
                         for item in plan.aspects if item.aspect_id not in seen)
    coverage = sum(by_aspect[item["aspect_id"]].weight * STATUS_VALUE[item["status"]]
                   for item in coverage_rows)
    claims = verification.get("claims", [])
    citations = verification.get("citation_checks", [])
    grounded = sum(item.get("status") == "supported" for item in claims) / len(claims) if claims else 0.0
    accuracy = sum(item.get("status") == "valid" for item in citations) / len(citations) if citations else 0.0
    support = sum(item["evidence_score"] for item in assessments) / len(assessments) if assessments else 0.0
    contradictions = verification.get("contradictions", [])
    penalty = .25 if any(item.get("severity") == "critical" for item in contradictions if isinstance(item, dict)) else .10 if contradictions else 0.0
    score = max(0.0, min(1.0, support * .40 + coverage * .35 + grounded * .15 + accuracy * .10 - penalty))
    level = "高" if score >= .8 else "中" if score >= .6 else "低"
    return {"score": score, "level": level, "evidence_support": support,
            "coverage_score": coverage, "grounded_claim_ratio": grounded,
            "citation_accuracy": accuracy, "contradiction_penalty": penalty,
            "aspects": coverage_rows, "claims": claims, "citation_checks": citations,
            "contradictions": contradictions}


def serializable_plan(plan: QueryPlan) -> dict:
    return asdict(plan)
