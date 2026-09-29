"""基于检索证据的 OpenAI 兼容 Chat 问答服务。"""

from __future__ import annotations

import time
import asyncio
from contextlib import suppress
from typing import Any, Callable, Iterator


class IncompleteAnswerError(RuntimeError):
    """流未正常完成，已显示的文本不可作为完整回答保存。"""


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

    def __init__(self, client_factory: Callable[..., Any] | None = None, retries: int = 1,
                 async_client_factory: Callable[..., Any] | None = None) -> None:
        self.client_factory = client_factory
        self.async_client_factory = async_client_factory
        self.retries = max(0, retries)

    def _client(self, api_key: str, base_url: str) -> Any:
        if self.client_factory:
            return self.client_factory(api_key=api_key, base_url=base_url, timeout=90.0)
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("未安装 openai 依赖，请先执行 pip install -r requirements.txt") from exc
        return OpenAI(api_key=api_key, base_url=base_url, timeout=90.0, max_retries=0)

    @staticmethod
    def _messages(question: str, context: str, api_key: str, base_url: str, model: str) -> list[dict]:
        if not all((question.strip(), context.strip(), api_key.strip(), base_url.strip(), model.strip())):
            raise ValueError("请先配置 Chat API，并确保检索到了代码证据")
        return [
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

    def stream_answer(self, question: str, context: str, api_key: str, base_url: str, model: str) -> Iterator[str]:
        """逐段返回文本；只有 stop 正常结束，否则抛错且禁止保存半截回答。

        SDK 消费 SSE 的 [DONE]，所以不能把迭代器耗尽视为成功。
        已输出文本后不重试，避免同一个气泡拼接两次生成的内容。
        """
        messages = self._messages(question, context, api_key, base_url, model)
        client = self._client(api_key, base_url)
        try:
            for attempt in range(self.retries + 1):
                stream = None
                emitted = False
                has_text = False
                completed = False
                try:
                    stream = client.chat.completions.create(
                        model=model, messages=messages, temperature=0.2, stream=True,
                    )
                    for chunk in stream:
                        for choice in chunk.choices or []:
                            if choice.index != 0:
                                continue
                            delta = choice.delta
                            content = getattr(delta, "content", None)
                            if isinstance(content, str) and content:
                                emitted = True
                                has_text = has_text or bool(content.strip())
                                yield content
                            reason = choice.finish_reason
                            if reason is not None:
                                if reason != "stop":
                                    detail = {"length": "回答达到长度限制，被截断",
                                              "content_filter": "回答被内容过滤中止",
                                              "tool_calls": "接口返回了工具调用，未完成文本回答",
                                              "function_call": "接口返回了函数调用，未完成文本回答"}
                                    raise IncompleteAnswerError(detail.get(reason, "接口未正常结束回答"))
                                completed = True
                                break
                        if completed:
                            break
                    if not completed:
                        raise IncompleteAnswerError("连接已结束，但未收到回答正常完成标记")
                    if not has_text:
                        raise IncompleteAnswerError("Chat API 未返回有效回答内容")
                    return
                except IncompleteAnswerError:
                    raise
                except Exception as exc:
                    if emitted:
                        raise IncompleteAnswerError(
                            f"流式连接中断（{type(exc).__name__}），回答未完成"
                        ) from exc
                    if attempt >= self.retries:
                        raise RuntimeError(f"Chat 流式请求失败：{type(exc).__name__}") from exc
                finally:
                    if stream is not None:
                        with suppress(Exception):
                            stream.close()
                time.sleep(0.8 * (attempt + 1))
        finally:
            with suppress(Exception):
                client.close()

    def answer(self, question: str, context: str, api_key: str, base_url: str, model: str) -> str:
        messages = self._messages(question, context, api_key, base_url, model)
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

    async def astream_answer(self, question, context, api_key, base_url, model):
        """可被 asyncio 取消的流；取消不重试，响应与客户端在所属线程释放。"""
        from openai import AsyncOpenAI
        messages = self._messages(question, context, api_key, base_url, model)
        factory = self.async_client_factory or AsyncOpenAI
        client = factory(api_key=api_key, base_url=base_url, timeout=90.0, max_retries=0)
        try:
            for attempt in range(self.retries + 1):
                stream = None
                emitted = has_text = completed = False
                try:
                    stream = await client.chat.completions.create(
                        model=model, messages=messages, temperature=0.2, stream=True,
                    )
                    async for chunk in stream:
                        for choice in chunk.choices or []:
                            if choice.index != 0:
                                continue
                            content = getattr(choice.delta, "content", None)
                            if isinstance(content, str) and content:
                                emitted = True
                                has_text = has_text or bool(content.strip())
                                yield content
                            if choice.finish_reason is not None:
                                if choice.finish_reason != "stop":
                                    reasons = {"length": "回答达到长度限制，被截断",
                                               "content_filter": "回答被内容过滤中止",
                                               "tool_calls": "接口返回工具调用，未完成文本回答",
                                               "function_call": "接口返回函数调用，未完成文本回答"}
                                    raise IncompleteAnswerError(reasons.get(choice.finish_reason, "接口未正常结束回答"))
                                completed = True
                                break
                        if completed:
                            break
                    if not completed:
                        raise IncompleteAnswerError("连接已结束，但未收到回答正常完成标记")
                    if not has_text:
                        raise IncompleteAnswerError("Chat API 未返回有效回答内容")
                    return
                except IncompleteAnswerError:
                    raise
                except Exception as exc:
                    if emitted:
                        raise IncompleteAnswerError(f"流式连接中断（{type(exc).__name__}），回答未完成") from exc
                    if attempt == self.retries:
                        raise RuntimeError(f"Chat 流式请求失败：{type(exc).__name__}") from exc
                finally:
                    if stream is not None:
                        with suppress(Exception):
                            await stream.close()
                await asyncio.sleep(0.8 * (attempt + 1))
        finally:
            await client.close()
