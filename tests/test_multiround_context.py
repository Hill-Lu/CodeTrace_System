from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace

from app.qa.chat_service import (
    ChatService,
    build_conversation_context,
    shrink_conversation_context,
)


class MultiRoundContextTests(unittest.TestCase):
    def test_context_keeps_only_recent_complete_turns(self):
        transcript = [
            {"role": "user", "content": "解释 login 函数"},
            {"role": "assistant", "content": "它负责身份校验"},
            {"role": "user", "content": "这个函数的调用流程是什么？"},
            {"role": "assistant", "content": "路由调用服务，再检查凭据"},
            {"role": "user", "content": "继续解释它与校验器的关系"},
            {"role": "assistant", "content": "它调用校验器完成凭据检查"},
            {"role": "user", "content": "这条未完成提问不能被带入"},
        ]

        context = build_conversation_context(transcript, max_turns=2, char_budget=2000)

        self.assertNotIn("解释 login 函数", context)
        self.assertIn("这个函数的调用流程是什么？", context)
        self.assertIn("继续解释它与校验器的关系", context)
        self.assertNotIn("这条未完成提问", context)

    def test_character_budget_never_cuts_a_question_or_answer(self):
        transcript = [
            {"role": "user", "content": "重要问题 " + "q" * 100},
            {"role": "assistant", "content": "完整回答 " + "a" * 100},
        ]
        context = build_conversation_context(transcript, max_turns=3, char_budget=150)

        self.assertEqual(context, "")

        fitting = build_conversation_context(transcript, max_turns=3, char_budget=600)
        self.assertLessEqual(len(fitting), 600)
        self.assertIn("重要问题", fitting)
        self.assertIn("完整回答", fitting)

    def test_overflow_shrinks_by_whole_turns(self):
        transcript = []
        for index in range(3):
            transcript.extend([
                {"role": "user", "content": f"问题{index}"},
                {"role": "assistant", "content": f"回答{index}"},
            ])
        context = build_conversation_context(transcript, max_turns=3, char_budget=2000)

        reduced = shrink_conversation_context(context)

        self.assertNotIn("问题0", reduced)
        self.assertNotIn("回答0", reduced)
        self.assertIn("问题1", reduced)
        self.assertIn("回答1", reduced)
        self.assertIn("问题2", reduced)
        self.assertIn("回答2", reduced)

    def test_fixed_follow_up_and_current_evidence_share_one_request(self):
        history = build_conversation_context([
            {"role": "user", "content": "解释 parse_config 函数"},
            {"role": "assistant", "content": "它读取配置并返回对象"},
        ])
        messages = ChatService._messages(
            "继续解释它的调用流程", "[证据 1] 当前版本源码", "key",
            "https://example.invalid", "model", history,
        )

        self.assertIn("parse_config", messages[-1]["content"])
        self.assertIn("继续解释它的调用流程", messages[-1]["content"])
        self.assertIn("当前版本源码", messages[-1]["content"])
        self.assertEqual(len(messages), 2)

    def test_request_metrics_count_calls_chars_and_optional_token_usage(self):
        service = ChatService()
        service.reset_request_metrics()
        started = service._begin_request([
            {"role": "system", "content": "系统"},
            {"role": "user", "content": "追问"},
        ])
        service._finish_request(
            started, 4,
            SimpleNamespace(usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2)),
        )

        metrics = service.request_metrics()
        self.assertEqual(metrics["requests"], 1)
        self.assertEqual(metrics["input_chars"], 4)
        self.assertEqual(metrics["output_chars"], 4)
        self.assertEqual(metrics["prompt_tokens"], 5)
        self.assertEqual(metrics["completion_tokens"], 2)
        self.assertEqual(len(metrics["request_latencies_ms"]), 1)
        self.assertGreaterEqual(metrics["elapsed_ms"], 0)

    def test_finish_request_accepts_bare_usage_payload_and_accumulates(self):
        service = ChatService()
        started = service._begin_request([{"role": "user", "content": "追问"}])
        service._finish_request(started, 1, SimpleNamespace(prompt_tokens=3, completion_tokens=2))
        service._finish_request(started, 1, SimpleNamespace(prompt_tokens=3, completion_tokens=2))
        # 既没有 usage 也没有 token 字段时保持为 None，不能写入假数据。
        service._finish_request(started, 1, SimpleNamespace())

        metrics = service.request_metrics()
        self.assertEqual(metrics["prompt_tokens"], 6)
        self.assertEqual(metrics["completion_tokens"], 4)
        self.assertEqual(metrics["output_chars"], 3)

    def test_streaming_usage_from_final_chunk_reaches_metrics(self):
        def stream_chunk(text=None, reason=None, usage=None):
            return SimpleNamespace(
                choices=[SimpleNamespace(index=0, delta=SimpleNamespace(content=text),
                                         finish_reason=reason)],
                usage=usage,
            )

        class Stream:
            def __init__(self):
                self.closed = False

            async def __aiter__(self):
                yield stream_chunk("回答")
                yield stream_chunk(None, "stop",
                                   SimpleNamespace(prompt_tokens=17, completion_tokens=9))

            async def close(self):
                self.closed = True

        class Client:
            def __init__(self):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
                self.closed = False

            async def create(self, **kwargs):
                return stream

            async def close(self):
                self.closed = True

        stream, client = Stream(), Client()
        service = ChatService(async_client_factory=lambda **kwargs: client, retries=0)

        async def collect():
            return [text async for text in service.astream_answer(
                "问题", "代码证据", "test-key", "https://example.invalid/v1", "test-model")]

        self.assertEqual(asyncio.run(collect()), ["回答"])
        metrics = service.request_metrics()
        self.assertEqual(metrics["requests"], 1)
        self.assertEqual(metrics["prompt_tokens"], 17)
        self.assertEqual(metrics["completion_tokens"], 9)
        self.assertEqual(metrics["output_chars"], 2)
        self.assertTrue(stream.closed)
        self.assertTrue(client.closed)


if __name__ == "__main__":
    unittest.main()
