from runpy import run_path
from threading import Event
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.conf import settings

from application.ai import pipeline
from application.ai.matching import SentenceTransformerEmbedding


@override_settings(AI_PRELOAD_MODELS=True)
class PreloadReadinessTests(TestCase):
    def test_gunicorn_imports_in_master_and_loads_in_worker(self):
        config = run_path(str(settings.BASE_DIR / "gunicorn.conf.py"))
        with patch.object(pipeline, "import_model_libraries") as imports, patch.object(
            pipeline, "start_model_preload"
        ) as preload:
            self.assertTrue(config["preload_app"])
            config["on_starting"](None)
            imports.assert_called_once_with()
            preload.assert_not_called()
            config["post_worker_init"](None)
            preload.assert_called_once_with()

    def test_loading_blocks_readiness_without_blocking_liveness(self):
        started, finish = Event(), Event()

        def warmup():
            started.set()
            finish.wait(5)

        with patch.object(pipeline, "_preload_state", "not_started"), patch.object(
            pipeline.MatchingPipeline, "get_default"
        ) as get_pipeline:
            get_pipeline.return_value.embedding.warmup.side_effect = warmup
            self.assertEqual(pipeline.model_preload_state(), "not_started")
            thread = pipeline.start_model_preload()
            try:
                self.assertTrue(started.wait(5))
                self.assertIsNone(pipeline.start_model_preload())
                response = self.client.get("/readyz")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json(), {"models": "loading"})
                self.assertEqual(self.client.get("/healthz").status_code, 200)
            finally:
                finish.set()
                thread.join(5)
            response = self.client.get("/readyz")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["models"], "ready")
            get_pipeline.return_value.embedding.warmup.assert_called_once()

    def test_failed_model_is_reported_with_fallback_readiness(self):
        with patch.object(pipeline, "_preload_state", "not_started"), patch.object(
            pipeline.MatchingPipeline, "get_default"
        ) as get_pipeline, self.assertLogs(pipeline.logger, level="ERROR"):
            embedder = SentenceTransformerEmbedding()
            get_pipeline.return_value.embedding = embedder
            with patch.object(embedder, "_load_model"):
                pipeline.start_model_preload().join(5)
            response = self.client.get("/readyz")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["models"], "failed")

    @override_settings(AI_PRELOAD_MODELS=False)
    def test_disabled_preload_keeps_the_previous_readiness_payload(self):
        with patch.object(pipeline, "_preload_state", "not_started"):
            self.assertIsNone(pipeline.start_model_preload())
            response = self.client.get("/readyz")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("models", response.json())


class HealthProbeOverHttpTests(TestCase):
    """With SECURE_SSL_REDIRECT on (production), probes over plain HTTP must not get a 301."""

    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_healthz_is_not_redirected_but_api_is(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.get("/api/csrf/").status_code, 301)
