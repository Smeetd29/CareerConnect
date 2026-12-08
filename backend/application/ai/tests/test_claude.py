"""Offline tests for the shared Claude helper: request shape, parsing, failure modes.

Requests go to an in-process mock transport; nothing reaches the API.
"""
import json
from threading import Barrier
from unittest.mock import patch

import anthropic
import httpx2
from django.test import SimpleTestCase, override_settings
from pydantic import BaseModel

from agents.tools import LLMClient
from application.ai import claude


class _Out(BaseModel):
    answer: str


def _message(model, content, stop_reason="end_turn"):
    return {
        "id": "msg_test", "type": "message", "role": "assistant", "model": model,
        "stop_reason": stop_reason, "stop_sequence": None, "content": content,
        "usage": {"input_tokens": 12, "output_tokens": 5},
    }


@override_settings(
    ANTHROPIC_API_KEY="sk-test", ANTHROPIC_MODEL="claude-opus-5-5",
    AI_EFFORT="low", AI_FAST_MODE=False, AI_DEFAULT_TIMEOUT_SECONDS=30,
)
class ClaudeHelperTests(SimpleTestCase):
    def setUp(self):
        self.requests = []
        self.reply = lambda body: _message(body["model"], [{"type": "text", "text": "hello"}])

        def handler(request):
            body = json.loads(request.content)
            self.requests.append((request, body))
            return httpx2.Response(200, json=self.reply(body))

        client = anthropic.Anthropic(
            api_key="sk-test", max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
        )
        patcher = patch.object(claude, "get_client", return_value=client)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_text_request_sets_effort_and_fallbacks_without_sampling_params(self):
        text, metrics = claude.generate_text("hi", route="test", max_tokens=1000)
        request, body = self.requests[0]
        self.assertEqual(text, "hello")
        self.assertEqual(body["output_config"], {"effort": "low"})
        self.assertEqual(body["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", request.headers["anthropic-beta"])
        self.assertNotIn("temperature", body)
        self.assertNotIn("speed", body)
        self.assertEqual(metrics["input_tokens"], 12)
        self.assertGreaterEqual(metrics["latency_ms"], 0)

    def test_text_skips_thinking_blocks(self):
        self.reply = lambda body: _message(body["model"], [
            {"type": "thinking", "thinking": "", "signature": "s"},
            {"type": "text", "text": "final"},
        ])
        text, _ = claude.generate_text("hi", route="test")
        self.assertEqual(text, "final")

    def test_refusal_raises_unavailable(self):
        self.reply = lambda body: _message(body["model"], [], stop_reason="refusal")
        with self.assertRaises(claude.ClaudeUnavailable):
            claude.generate_text("hi", route="test")

    @override_settings(ANTHROPIC_MODEL="claude-haiku-5-5")
    def test_no_fallbacks_on_models_without_support(self):
        claude.generate_text("hi", route="test")
        _, body = self.requests[0]
        self.assertNotIn("fallbacks", body)

    @override_settings(AI_FAST_MODE=True)
    def test_fast_mode_is_opt_in(self):
        claude.generate_text("hi", route="test")
        self.assertEqual(self.requests[0][1]["speed"], "fast")

    def test_parsed_output_uses_schema_not_prompt(self):
        self.reply = lambda body: _message(body["model"], [{"type": "text", "text": '{"answer": "42"}'}])
        parsed, _ = claude.generate_parsed(_Out, "question", route="test")
        _, body = self.requests[0]
        self.assertEqual(parsed.answer, "42")
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("schema", body["messages"][0]["content"])

    def test_llm_client_runs_batch_concurrently_in_order(self):
        all_requests_started = Barrier(4, timeout=10)

        def reply_after_batch_starts(body):
            all_requests_started.wait()
            return _message(body["model"], [{"type": "text", "text": body["messages"][0]["content"].upper()}])
        self.reply = reply_after_batch_starts
        out = LLMClient(enabled=True).generate_many(["a", "b", "c", "d"])
        self.assertEqual(out, ["A", "B", "C", "D"])
        self.assertEqual(len(self.requests), 4)

    def test_llm_client_falls_back_on_error(self):
        self.reply = lambda body: _message(body["model"], [], stop_reason="refusal")
        text = LLMClient(enabled=True).generate("Write a rationale", route="test")
        self.assertIn("alignment", text)


class ClaudeConfigTests(SimpleTestCase):
    @override_settings(ANTHROPIC_API_KEY="")
    def test_unset_key_is_not_configured(self):
        self.assertFalse(claude.is_configured())

    @override_settings(ANTHROPIC_API_KEY="xx")
    def test_dummy_key_is_not_configured(self):
        self.assertFalse(claude.is_configured())

    @override_settings(ANTHROPIC_API_KEY="sk-ant-api03-" + "x" * 40)
    def test_real_looking_key_is_configured(self):
        self.assertTrue(claude.is_configured())

    @override_settings(ANTHROPIC_API_KEY="sk-real", AI_DEFAULT_TIMEOUT_SECONDS=30)
    def test_client_is_reused(self):
        claude._client = None
        self.assertIs(claude.get_client(), claude.get_client())
        self.assertEqual(claude.get_client().max_retries, 1)
        claude._client = None
