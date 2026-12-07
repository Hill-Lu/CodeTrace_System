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

    def test_streaming_usage_and_trailer_boundaries(self):
        for usage_at in ("before", "before_revised", "stop", "stop_partial_revised", "trailer", "partial",
                         "malformed", "unicode_digit", "oversized_digit", "trailer_disconnect", "stall",
                         "keepalive"):
            with self.subTest(usage_at=usage_at):
                self._check_stream_usage(usage_at)

    def test_stream_options_fallback_before_output(self):
        class BadRequest(Exception):
            status_code = 400
            body = {"error": {"message": "Unsupported parameter"}}

        class GenericParamError(Exception):
            status_code = 400
            param = "body"
            body = {"error": {"param": "body", "message": "Unknown field: stream_options"}}

        class NestedOptionError(Exception):
            status_code = 400
            param = "include_usage"
            body = {"error": {"param": "include_usage", "message": "Unsupported parameter: include_usage"}}

        for error in (TypeError("unexpected keyword argument 'stream_options'"),
                      BadRequest("Error code: 400 - {'error': {'message': 'Unsupported parameter'}}"),
                      GenericParamError("Unknown field: stream_options"),
                      NestedOptionError("Unsupported parameter: include_usage")):
            with self.subTest(error=error):
                self._check_stream_usage("absent", rejection=error)

    def test_stream_options_rejection_in_first_sse_event(self):
        from openai import APIError

        request = SimpleNamespace(headers={})
        for error in (
            APIError("Invalid request", request,
                     body={"error": {"param": "stream_options.include_usage"}}),
            APIError("Error", request,
                     body={"error": {"message": "Unsupported parameter"}}),
            APIError("Error", request,
                     body="Unsupported parameter: stream_options"),
        ):
            with self.subTest(error=error):
                self._check_stream_usage("absent", rejection=error, reject_in_stream=True)

    def _check_stream_usage(self, usage_at, rejection=None, reject_in_stream=False):
        from unittest.mock import patch

        calls = []
        streams = []
        trailer_pulls = []

        def stream_chunk(text=None, reason=None, usage=None):
            return SimpleNamespace(
                choices=[SimpleNamespace(index=0, delta=SimpleNamespace(content=text),
                                         finish_reason=reason)],
                usage=usage,
            )

        class Stream:
            def __init__(self, reject):
                self.reject = reject
                self.closed = False

            async def __aiter__(self):
                if self.reject:
                    raise rejection
                usage = SimpleNamespace(prompt_tokens=17, completion_tokens=9)
                before_usage = (
                    usage if usage_at == "before"
                    else SimpleNamespace(prompt_tokens=17, completion_tokens=1)
                    if usage_at in ("before_revised", "stop_partial_revised")
                    else SimpleNamespace(prompt_tokens=17, completion_tokens=None) if usage_at == "partial"
                    else None
                )
                stop_usage = (
                    usage if usage_at == "stop"
                    else SimpleNamespace(prompt_tokens=17, completion_tokens=None)
                    if usage_at == "stop_partial_revised"
                    else None
                )
                yield stream_chunk("回答", usage=before_usage)
                yield stream_chunk(reason="stop", usage=stop_usage)
                trailer_pulls.append("entered")
                if usage_at == "before_revised":
                    yield SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=17, completion_tokens=20))
                if usage_at == "stop_partial_revised":
                    yield SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=None, completion_tokens=20))
                if usage_at == "stall":
                    await asyncio.Event().wait()
                if usage_at == "keepalive":
                    while True:
                        await asyncio.sleep(0)
                        yield stream_chunk()
                if usage_at == "trailer":
                    yield stream_chunk("ignore", "length")
                    yield SimpleNamespace(choices=[], usage=usage)
                if usage_at == "partial":
                    yield SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=None, completion_tokens=9))
                if usage_at == "malformed":
                    yield SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens="unknown", completion_tokens=9))
                if usage_at == "unicode_digit":
                    yield SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens="²", completion_tokens=9))
                if usage_at == "oversized_digit":
                    yield SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens="9" * 5000, completion_tokens=9))
                if usage_at == "trailer_disconnect":
                    yield SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=17, completion_tokens=None))
                    raise OSError("trailer disconnected")
                trailer_pulls.append("past usage")

            async def close(self):
                self.closed = True

        class Client:
            def __init__(self):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
                self.closed = False

            async def create(self, **kwargs):
                calls.append(kwargs)
                reject = rejection is not None and "stream_options" in kwargs
                if reject and not reject_in_stream:
                    raise rejection
                if streams:
                    self_test.assertTrue(streams[-1].closed)
                stream = Stream(reject)
                streams.append(stream)
                return stream

            async def close(self):
                self.closed = True

        self_test = self
        client = Client()
        service = ChatService(async_client_factory=lambda **kwargs: client, retries=0)

        async def collect():
            return [text async for text in service.astream_answer(
                "问题", "代码证据", "test-key", "https://example.invalid/v1", "test-model")]

        async def run():
            return await asyncio.wait_for(collect(), 1.0)

        with patch("app.qa.chat_service._USAGE_TRAILER_TIMEOUT", 0.05):
            self.assertEqual(asyncio.run(run()), ["回答"])
        draining = usage_at in ("before", "before_revised", "stop_partial_revised", "stall", "keepalive",
                                "trailer", "partial", "malformed", "unicode_digit", "oversized_digit",
                                "trailer_disconnect")
        expected_pulls = (
            ["entered", "past usage"] if usage_at in (
                "before", "partial", "malformed", "unicode_digit", "oversized_digit"
            )
            else ["entered"] if draining
            else []
        )
        self.assertEqual(trailer_pulls, expected_pulls)
        metrics = service.request_metrics()
        self.assertEqual(len(calls), 1 if rejection is None else 2)
        self.assertEqual(calls[0]["stream_options"], {"include_usage": True})
        if rejection is not None:
            self.assertEqual(calls[1], {k: v for k, v in calls[0].items() if k != "stream_options"})
        self.assertEqual(metrics["requests"], len(calls))
        expected_prompt = 17 if usage_at in (
            "before", "before_revised", "stop", "stop_partial_revised", "trailer", "partial",
            "trailer_disconnect"
        ) else None
        expected_completion = (
            20 if usage_at in ("before_revised", "stop_partial_revised")
            else 9 if usage_at in (
                "before", "stop", "trailer", "partial", "malformed", "unicode_digit", "oversized_digit"
            ) else None
        )
        self.assertEqual(metrics["prompt_tokens"], expected_prompt)
        self.assertEqual(metrics["completion_tokens"], expected_completion)
        self.assertEqual(metrics["output_chars"], 2)
        self.assertTrue(all(stream.closed for stream in streams))
        self.assertTrue(client.closed)

    def test_confirmed_stream_options_rejection_is_remembered_per_endpoint_and_model(self):
        calls = []

        def stream_chunk(text=None, reason=None):
            return SimpleNamespace(
                choices=[SimpleNamespace(index=0, delta=SimpleNamespace(content=text),
                                         finish_reason=reason)],
                usage=None,
            )

        class Stream:
            async def __aiter__(self):
                yield stream_chunk("回答")
                yield stream_chunk(reason="stop")

            async def close(self):
                pass

        class Client:
            def __init__(self):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

            async def create(self, **kwargs):
                calls.append(kwargs)
                if kwargs["model"] == "model-a" and "stream_options" in kwargs:
                    raise TypeError("unexpected keyword argument 'stream_options'")
                return Stream()

            async def close(self):
                pass

        service = ChatService(async_client_factory=lambda **kwargs: Client(), retries=0)

        async def ask(model: str):
            return [text async for text in service.astream_answer(
                "问题", "代码证据", "test-key", "https://example.invalid/v1/", model)]

        # 第 1 轮 model-a 拒绝后降级成功并记住该 (endpoint, model)。
        self.assertEqual(asyncio.run(ask("model-a")), ["回答"])
        # 第 2 轮同端点同模型直接跳过 stream_options，仅发起 1 次请求。
        self.assertEqual(asyncio.run(ask("model-a")), ["回答"])
        # 切换模型时不受影响，仍会正常请求 stream_options。
        self.assertEqual(asyncio.run(ask("model-b")), ["回答"])

        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0]["stream_options"], {"include_usage": True})
        self.assertNotIn("stream_options", calls[1])
        self.assertNotIn("stream_options", calls[2])
        self.assertEqual(calls[3]["stream_options"], {"include_usage": True})


if __name__ == "__main__":
    unittest.main()
