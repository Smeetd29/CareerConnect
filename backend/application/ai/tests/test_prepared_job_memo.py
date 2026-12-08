"""Parsed jobs are reused across requests, but never after the job changes."""
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from application.ai import recommendations
from application.ai.recommendations import JobRecommendationService


def _job(description="Build REST APIs with Python and Django. 3+ years experience.", **kw):
    base = dict(id=1, title="Backend Engineer", description=description, category="Engineering",
                required_skills=None, preferred_skills=None)
    base.update(kw)
    return SimpleNamespace(**base)


class PreparedJobMemoTests(SimpleTestCase):
    def setUp(self):
        recommendations._PREPARED_JOB_MEMO.clear()
        self.addCleanup(recommendations._PREPARED_JOB_MEMO.clear)
        self.svc = JobRecommendationService()

    def test_second_call_reuses_parse_but_uses_current_job_object(self):
        first = self.svc._prepare_job(_job())
        with mock.patch.object(self.svc, "_prepare_job_uncached", side_effect=AssertionError("re-parsed")):
            newer = _job()  # same content, new object (e.g. fresh DB row with new recruiter data)
            second = self.svc._prepare_job(newer)
        self.assertIs(second.job, newer)
        self.assertEqual(second.job_text, first.job_text)
        self.assertEqual(second.job_doc.required_skill_candidates, first.job_doc.required_skill_candidates)

    def test_matches_uncached_result(self):
        job = _job()
        cached = self.svc._prepare_job(job)
        fresh = self.svc._prepare_job_uncached(job)
        self.assertEqual(cached.job_text, fresh.job_text)
        self.assertEqual(cached.cleaned_job, fresh.cleaned_job)
        self.assertEqual(cached.job_doc.seniority_label, fresh.job_doc.seniority_label)
        self.assertEqual(cached.job_doc.required_years, fresh.job_doc.required_years)

    def test_edited_job_is_parsed_again(self):
        self.svc._prepare_job(_job())
        for changed in (_job(description="Lead a team building Go microservices."), _job(title="Data Engineer"),
                        _job(required_skills=["Go"]), _job(category="Data")):
            with mock.patch.object(self.svc, "_prepare_job_uncached", wraps=self.svc._prepare_job_uncached) as spy:
                self.svc._prepare_job(changed)
            self.assertEqual(spy.call_count, 1, changed)

    def test_memo_is_bounded(self):
        with mock.patch.object(recommendations, "_PREPARED_JOB_MEMO_LIMIT", 2):
            for i in range(5):
                self.svc._prepare_job(_job(id=i))
        self.assertEqual(len(recommendations._PREPARED_JOB_MEMO), 2)


class JobVectorMemoTests(SimpleTestCase):
    """Regression: every request re-encoded every job (LocMemCache holds 300 entries)."""

    def setUp(self):
        recommendations._JOB_VECTOR_MEMO.clear()
        self.addCleanup(recommendations._JOB_VECTOR_MEMO.clear)

    def _service(self):
        import numpy as np

        calls = []

        class Embedder:
            _model_name = "fake"
            _model = object()

            def embed_batch(self, texts):
                calls.append(list(texts))
                return np.array([[float(len(t)), 1.0] for t in texts], dtype=np.float32)

        pipeline = SimpleNamespace(embedding=Embedder())
        return JobRecommendationService(pipeline=pipeline), calls

    def _prepared(self, text, title="Backend Engineer"):
        return recommendations._PreparedRecommendationJob(
            SimpleNamespace(title=title, category="Engineering"), "clean", None, text
        )

    def test_vectors_are_reused_and_edited_jobs_re_encoded(self):
        svc, calls = self._service()
        jobs = [self._prepared("job a"), self._prepared("job bb")]
        first = svc._job_embeddings(jobs)
        self.assertEqual(len(first), 4)
        self.assertEqual(len(calls), 1)
        second = svc._job_embeddings(jobs)
        self.assertEqual(len(calls), 1)  # nothing re-encoded
        for a, b in zip(first, second):
            self.assertEqual(list(a), list(b))
        svc._job_embeddings([self._prepared("job a edited"), jobs[1]])
        self.assertEqual(calls[-1], ["job a edited", "Backend Engineer Engineering"])

    def test_order_is_job_then_title_per_job(self):
        svc, _ = self._service()
        out = svc._job_embeddings([self._prepared("x"), self._prepared("yyy", title="T")])
        self.assertEqual([float(v[0]) for v in out], [1.0, float(len("Backend Engineer Engineering")), 3.0, float(len("T Engineering"))])
