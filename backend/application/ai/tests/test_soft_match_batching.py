"""soft_match_skill must embed all uncached skills in one batch and keep its matching result."""
import numpy as np
from django.test import SimpleTestCase

from application.ai import extraction


class _CountingEmbedder:
    def __init__(self):
        self.batch_calls = 0
        self.vectors = {
            "rest apis": [1.0, 0.0], "restful services": [0.95, 0.31],
            "cooking": [0.0, 1.0], "gardening": [0.1, 0.99],
        }

    def embed_batch(self, texts):
        self.batch_calls += 1
        return np.array([self.vectors[t] for t in texts], dtype=np.float32)


class SoftMatchBatchingTests(SimpleTestCase):
    def setUp(self):
        extraction._SKILL_EMB_CACHE.clear()
        self.addCleanup(extraction._SKILL_EMB_CACHE.clear)

    def test_one_batch_for_all_uncached_skills_and_cached_afterwards(self):
        embedder = _CountingEmbedder()
        matched, evidence = extraction.soft_match_skill(
            "REST APIs", ["Cooking", "RESTful services", "Gardening"], embedder, threshold=0.8
        )
        self.assertTrue(matched)
        self.assertTrue(evidence.startswith("RESTful services (soft 0.95"))
        self.assertEqual(embedder.batch_calls, 1)
        extraction.soft_match_skill("REST APIs", ["Cooking", "Gardening"], embedder, threshold=0.8)
        self.assertEqual(embedder.batch_calls, 1)  # everything already cached

    def test_below_threshold_is_not_a_match(self):
        matched, evidence = extraction.soft_match_skill(
            "rest apis", ["cooking", "gardening"], _CountingEmbedder(), threshold=0.8
        )
        self.assertFalse(matched)
        self.assertIsNone(evidence)


class BoundedSkillCacheTests(SimpleTestCase):
    """Regression: _SKILL_EMB_CACHE used to be an unbounded dict (memory grew forever)."""

    def test_cache_evicts_least_recently_used_beyond_cap(self):
        cache = extraction._BoundedEmbeddingCache(max_entries=2)
        cache["a"] = np.array([1.0])
        cache["b"] = np.array([2.0])
        cache.get("a")  # touch "a", so "b" is now the oldest
        cache["c"] = np.array([3.0])
        self.assertEqual(len(cache), 2)
        self.assertIn("a", cache)
        self.assertNotIn("b", cache)
        self.assertIn("c", cache)

    def test_match_still_works_when_one_call_exceeds_the_cap(self):
        original = extraction._SKILL_EMB_CACHE
        extraction._SKILL_EMB_CACHE = extraction._BoundedEmbeddingCache(max_entries=1)
        self.addCleanup(setattr, extraction, "_SKILL_EMB_CACHE", original)
        matched, evidence = extraction.soft_match_skill(
            "REST APIs", ["Cooking", "RESTful services", "Gardening"], _CountingEmbedder(), threshold=0.8
        )
        self.assertTrue(matched)
        self.assertTrue(evidence.startswith("RESTful services"))
        self.assertEqual(len(extraction._SKILL_EMB_CACHE), 1)
