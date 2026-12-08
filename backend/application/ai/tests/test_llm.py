from collections import deque
import json
from unittest.mock import patch

import groq
import httpx
from django.test import SimpleTestCase, override_settings
from pydantic import BaseModel, Field

from agents.tools import get_llm
from application.ai import claude, llm
from application.ai.intelligence import build_resume_insights


class Evidence(BaseModel):
    text: str = Field(max_length=5)


class StructuredOutput(BaseModel):
    summary: str = Field(max_length=8)
    evidence: list[Evidence] = Field(max_length=2)


@override_settings(GROQ_API_KEY="gsk_mocked_key_only_for_tests", GROQ_TIMEOUT_SECONDS=20)
class GroqClientTests(SimpleTestCase):
    def test_groq_client_is_reused_with_the_configured_timeout_and_retry(self):
        with patch.object(llm, "_groq_client", None), patch.object(llm, "_groq_client_config", None), patch("groq.Groq") as create:
            self.assertIs(llm._get_groq_client(), llm._get_groq_client())
        create.assert_called_once()
        self.assertEqual(create.call_args.kwargs["timeout"], 20)
        self.assertEqual(create.call_args.kwargs["max_retries"], 1)


@override_settings(
    LLM_PROVIDER="groq", GROQ_API_KEY="gsk_mocked_key_only_for_tests", GROQ_MODEL="openai/gpt-oss-120b",
    GROQ_TIMEOUT_SECONDS=20, GROQ_TOKENS_PER_MINUTE=8000, GROQ_REQUESTS_PER_MINUTE=10,
)
class GroqHelperTests(SimpleTestCase):
    def setUp(self):
        self.requests = []
        self.response_text = "Synthetic answer"
        self.status_code = 200
        self.client = groq.Groq(
            api_key="mock", base_url="https://groq.invalid/openai/v1/", max_retries=1,
            http_client=groq.DefaultHttpxClient(
                transport=httpx.MockTransport(self.handle_request),
                event_hooks={"response": [llm._disable_groq_rate_limit_retry]},
            ),
        )
        self.addCleanup(self.client.close)
        for patcher in (
            patch.object(llm, "_get_groq_client", return_value=self.client),
            patch.object(llm, "_groq_usage", deque()),
            patch.object(llm, "_groq_cooldown_until", 0.0),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def handle_request(self, request):
        self.requests.append(request)
        if self.status_code == 429:
            return httpx.Response(429, headers={"Retry-After": "30"}, json={"error": {"message": "Rate limit"}})
        return httpx.Response(200, json={
            "id": "mock-response", "object": "chat.completion", "created": 1, "model": "openai/gpt-oss-120b",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": self.response_text}}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 5, "total_tokens": 35},
        })

    def test_text_request_and_usage(self):
        text, metrics = llm.generate_text("Draft a note", route="test", system="Be concise", max_tokens=64, timeout=3)
        self.assertEqual(text, "Synthetic answer")
        self.assertEqual(metrics["provider"], "groq")
        self.assertEqual(metrics["input_tokens"], 30)
        self.assertEqual(metrics["output_tokens"], 5)
        body = json.loads(self.requests[0].content)
        self.assertEqual(body, {
            "model": "openai/gpt-oss-120b", "max_tokens": 64,
            "messages": [{"role": "system", "content": "Be concise"}, {"role": "user", "content": "Draft a note"}],
        })
        self.assertEqual(self.requests[0].extensions["timeout"]["read"], 3)

    def test_json_mode_trims_lists_and_nested_strings(self):
        self.response_text = '{"summary":"long summary", "evidence":[{"text":"Python"},{"text":"Django"},null]}'
        parsed, _ = llm.generate_parsed(StructuredOutput, "Summarize", route="test", max_tokens=120)
        self.assertEqual(parsed.model_dump(), {"summary": "long sum", "evidence": [{"text": "Pytho"}, {"text": "Djang"}]})
        body = json.loads(self.requests[0].content)
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertIn("JSON object", body["messages"][0]["content"])
        self.assertEqual(body["max_tokens"], 120)
        self.assertNotIn("output_config", body)

    def test_empty_invalid_json_and_invalid_types_use_compatible_exception(self):
        self.assertIs(claude.ClaudeUnavailable, llm.LLMUnavailable)
        for invalid in ("", "not JSON", '{"summary":"short","evidence":[null]}'):
            with self.subTest(invalid=invalid), self.assertRaises(claude.ClaudeUnavailable):
                self.response_text = invalid
                llm.generate_parsed(StructuredOutput, "Summarize", route="test", max_tokens=120)

    def test_rate_limit_falls_back_without_retry_or_later_request(self):
        self.status_code = 429
        for _ in range(2):
            self.assertIn("alignment", get_llm().generate("Write a rationale"))
        self.assertEqual(len(self.requests), 1)

    @override_settings(GROQ_TOKENS_PER_MINUTE=700)
    def test_token_budget_skips_request_and_falls_back(self):
        self.assertEqual(get_llm().generate("Write a rationale"), "Synthetic answer")
        self.assertIn("alignment", get_llm().generate("Write a rationale"))
        self.assertEqual(len(self.requests), 1)

    def test_switches_providers_without_using_the_inactive_key(self):
        agent = get_llm()
        self.assertTrue(agent.enabled)
        with override_settings(LLM_PROVIDER="anthropic", ANTHROPIC_API_KEY=""):
            self.assertFalse(agent.enabled)
            self.assertIn("alignment", agent.generate("Write a rationale"))
        self.assertEqual(agent.generate("Write a rationale"), "Synthetic answer")
        self.assertEqual(len(self.requests), 1)

    @override_settings(GROQ_INSIGHTS_MAX_RESUME_CHARS=240)
    def test_resume_contacts_are_redacted_before_groq_transport(self):
        self.response_text = json.dumps({"skills": [{"skill": "Python", "evidence": "Python"}]})
        result = build_resume_insights(
            "Alex Candidate\nowner@example.com\n\nSKILLS\nPython, Django.\n\nPROJECTS\n"
            "Built a Python API. Email helper@example.com or +1 202-555-0171. Link https://example.com/profile.\n"
            + "Implemented validation and indexing. " * 25
        )
        self.assertEqual(result["generation_status"], "llm")
        payload = json.loads(self.requests[0].content)["messages"][-1]["content"]
        sent_resume = json.loads(payload)["resume"]
        self.assertIn("Python", sent_resume)
        self.assertLessEqual(len(sent_resume), 240)
        for contact in ("Alex Candidate", "owner@example.com", "helper@example.com", "555-0171", "example.com/profile"):
            self.assertNotIn(contact, payload)
