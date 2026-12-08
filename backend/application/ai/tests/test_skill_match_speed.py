"""Speed fixes for recommendations at 1,000 jobs: match memo and batched skill embeddings."""
from unittest import TestCase

import numpy as np

from application.ai import extraction
from application.ai.extraction import (
    _SKILL_EMB_CACHE,
    evaluate_skill_coverage,
    match_skill,
    warm_skill_embeddings,
)


class _CountingEmbedder:
    """Deterministic fake: a vector per string, counting model calls."""

    def __init__(self):
        self.batch_calls = 0
        self.texts = []

    def embed_batch(self, texts):
        self.batch_calls += 1
        self.texts.extend(texts)
        return [self._vec(t) for t in texts]

    def embed_text(self, text):
        return self.embed_batch([text])[0]

    @staticmethod
    def _vec(text):
        rng = np.random.default_rng(abs(hash(text)) % (2**32))
        return rng.normal(size=8).astype(np.float32)


class MatchMemoTests(TestCase):
    def setUp(self):
        extraction._MATCH_MEMO.clear()

    def test_memoised_coverage_equals_direct_match_skill(self):
        required = ["Python", "Django REST Framework", "AWS/GCP", "Kubernetes and Docker", "Go"]
        candidate = ["python", "django", "aws", "docker", "kubernetes"]
        first = evaluate_skill_coverage(required, candidate)
        second = evaluate_skill_coverage(required, candidate)  # served from the memo
        self.assertEqual(first, second)
        cand_lower = {s.lower() for s in candidate}
        cand_lower |= {extraction._DEFAULT_NORMALIZER.normalize(s).lower() for s in candidate}
        for req in required:
            direct = match_skill(req, cand_lower)
            self.assertEqual(direct[0], req in {p[0] for p in first[1]}, req)

    def test_memo_is_keyed_by_candidate_skills(self):
        self.assertEqual(evaluate_skill_coverage(["Rust"], ["rust"])[0], 1.0)
        self.assertEqual(evaluate_skill_coverage(["Rust"], ["java"])[0], 0.0)

    def test_memo_is_bounded(self):
        old = extraction._MATCH_MEMO_LIMIT
        extraction._MATCH_MEMO_LIMIT = 5
        try:
            for i in range(20):
                evaluate_skill_coverage([f"skill{i}"], ["python"])
            self.assertLessEqual(len(extraction._MATCH_MEMO), 5)
        finally:
            extraction._MATCH_MEMO_LIMIT = old


class WarmSkillEmbeddingTests(TestCase):
    def setUp(self):
        _SKILL_EMB_CACHE.clear()
        extraction._MATCH_MEMO.clear()

    def tearDown(self):
        _SKILL_EMB_CACHE.clear()

    def test_one_batch_then_soft_match_needs_no_model_call(self):
        emb = _CountingEmbedder()
        added = warm_skill_embeddings(["Terraform", "AWS/GCP", "python"], emb)
        self.assertEqual(emb.batch_calls, 1)
        self.assertIn("aws", emb.texts)  # alternatives are split like match_skill does
        self.assertIn("gcp", emb.texts)
        self.assertEqual(added, len(emb.texts))
        emb.batch_calls = 0
        evaluate_skill_coverage(["Terraform"], ["python"], embedder=emb)
        self.assertEqual(emb.batch_calls, 0)

    def test_skips_cached_and_handles_missing_embedder(self):
        emb = _CountingEmbedder()
        warm_skill_embeddings(["Terraform"], emb)
        self.assertEqual(warm_skill_embeddings(["terraform", " Terraform "], emb), 0)
        self.assertEqual(warm_skill_embeddings(["Go"], None), 0)
