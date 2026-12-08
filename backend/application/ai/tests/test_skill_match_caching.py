"""Memoised normalize and cached skill regexes must behave exactly like the uncached code."""
import re

from django.test import SimpleTestCase

from application.ai import extraction, ranking
from application.ai.extraction import SkillNormalizer, match_skill, standalone_term_pattern, word_pattern


class NormalizerMemoTests(SimpleTestCase):
    def test_memo_is_cleared_when_aliases_change(self):
        norm = SkillNormalizer()
        self.assertEqual(norm.normalize("fooql"), "fooql")
        norm.add_aliases({"fooql": "FooQL"})
        self.assertEqual(norm.normalize("fooql"), "FooQL")  # not the stale memoised value

    def test_memoised_results_match_uncached(self):
        norm = SkillNormalizer()
        for raw in ["", "   ", "Python 3.11", " react ", "k8s", "Unknown Skill"]:
            self.assertEqual(norm.normalize(raw), norm._normalize_uncached(raw) if raw else raw)
            self.assertEqual(norm.normalize(raw), norm.normalize(raw))

    def test_memo_is_bounded(self):
        norm = SkillNormalizer()
        norm._MEMO_LIMIT = 3
        for i in range(10):
            norm.normalize(f"skill{i}")
        self.assertLessEqual(len(norm._memo), 3)


class CachedPatternTests(SimpleTestCase):
    def test_patterns_equal_the_original_inline_regexes(self):
        for term in ["c++", "node.js", "go", "ci/cd", "r"]:
            self.assertEqual(word_pattern(term).pattern, rf"\b{re.escape(term)}\b")
            self.assertEqual(
                standalone_term_pattern(term).pattern, r"(?<![\w.])" + re.escape(term) + r"(?![\w])"
            )

    def test_match_skill_and_profile_coverage_unchanged(self):
        self.assertEqual(match_skill("Experience with Docker containers", {"docker"}), (True, "Docker"))
        self.assertEqual(match_skill("Kubernetes", {"docker"}), (False, None))
        self.assertAlmostEqual(ranking.profile_coverage({"python": 1.0, "go": 1.0}, "We use Python and Django"), 1.0)
        self.assertEqual(ranking.profile_coverage({"go": 1.0}, "golang only"), 0.0)
