"""The backend must start with the default provider even if the groq SDK is absent."""
import importlib
import sys
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings


class OptionalGroqImportTests(SimpleTestCase):
    def _reload_without_groq(self):
        import application.ai.llm as llm
        with patch.dict(sys.modules, {"groq": None}):
            module = importlib.reload(llm)
        self.addCleanup(importlib.reload, llm)
        return module

    def test_module_imports_without_groq(self):
        module = self._reload_without_groq()
        self.assertIsNone(module.groq)

    @override_settings(LLM_PROVIDER="groq", GROQ_API_KEY="gsk_" + "x" * 40)
    def test_groq_provider_reports_unconfigured_without_sdk(self):
        module = self._reload_without_groq()
        self.assertFalse(module.is_configured())
        with self.assertRaises(module.LLMUnavailable):
            module._get_groq_client()
