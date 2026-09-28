"""基于检索证据的 OpenAI 兼容 Chat 问答服务。"""

from __future__ import annotations

import time
from typing import Any, Callable


def evidence_level(score: float) -> tuple[str, str]:
    """将归一化内积相似度转成面向用户的证据提示。"""
    if score >= 0.75:
        return "高", "检索结果与问题高度相关"
    if score >= 0.50:
        return "中", "检索结果可作为回答依据，建议核对源码"
    return "低", "检索相关性有限，回答应结合源码进一步确认"


def build_evidence_context(rows: list[Any], scores: dict[str, float], limit: int = 6) -> tuple[str, list[dict[str, Any]]]:
    """为模型构造带编号的、可追溯的源码证据上下文。"""
    evidence: list[dict[str, Any]] = []
    sections: list[str] = []
    for number, row in enumerate(rows[:limit], 1):
        score = float(scores.get(row["chunk_id"], 0.0))
        evidence.append({
            "number": number,
            "chunk_id": row["chunk_id"],
            "path": row["relative_path"],
            "symbol": row["symbol_name"] or "未命名",
            "start_line": row["start_line"],
            "end_line": row["end_line"],
            "score": score,
        })
        sections.append(
            f"[证据 {number}] {row['relative_path']}:{row['start_line']}-{row['end_line']} "
            f"({row['node_type']} {row['symbol_name'] or '未命名'})\n{row['content']}"
        )
    return "\n\n".join(sections), evidence


class ChatService:
    """调用 OpenAI 兼容 Chat Completions API，不持久化 API Key。"""

    def __init__(self, client_factory: Callable[..., Any] | None = None, retries: int = 1) -> None:
        self.client_factory = client_factory
        self.retries = max(0, retries)

    def _client(self, api_key: str, base_url: str) -> Any:
        if self.client_factory:
            return self.client_factory(api_key=api_key, base_url=base_url, timeout=90.0)
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("未安装 openai 依赖，请先执行 pip install -r requirements.txt") from exc
        return OpenAI(api_key=api_key, base_url=base_url, timeout=90.0, max_retries=0)

    def answer(self, question: str, context: str, api_key: str, base_url: str, model: str) -> str:
        if not all((question.strip(), context.strip(), api_key.strip(), base_url.strip(), model.strip())):
            raise ValueError("请先配置 Chat API，并确保检索到了代码证据")
        messages = [
            {
                "role": "system",
                "content": (
                    "你是代码审查与问答助手。只能依据给出的源码证据回答，不要编造。"
                    "使用中文，简洁说明结论和依据；每一个重要结论后标明证据编号，如 [1]。"
                    "证据不足时明确说明。"
                ),
            },
            {"role": "user", "content": f"问题：{question}\n\n源码证据：\n{context}"},
        ]
        last_error: Exception | None = None
        client = self._client(api_key, base_url)
        for attempt in range(self.retries + 1):
            try:
                response = client.chat.completions.create(model=model, messages=messages, temperature=0.2)
                content = response.choices[0].message.content
                if content and content.strip():
                    return content.strip()
                raise RuntimeError("Chat API 未返回回答内容")
            except Exception as exc:
                last_error = exc
                if attempt < self.retries:
                    time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"Chat 接口调用失败：{type(last_error).__name__}") from last_error
