"""Recommendation quality fixes from the deploy-readiness pass."""
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from application.ai import recommendations
from application.ai.ranking import level_fit_adjust
from application.ai.recommendations import JobDocument, JobRecommendationDTO, JobRecommendationService
from jobs.models import Job
from users.models import CandidateProfile, User


class LevelFitTests(TestCase):
    def test_jobs_two_or_more_levels_below_are_lowered_not_removed(self):
        self.assertEqual(level_fit_adjust(80, "senior", "mid"), 80)        # one level: free
        self.assertEqual(level_fit_adjust(80, "senior", "junior"), 74)     # two below: -6
        self.assertEqual(level_fit_adjust(80, "lead", "intern"), 62)       # four below: -18
        self.assertEqual(level_fit_adjust(80, "intern", "senior"), 74)     # three above: -3 x 2
        self.assertEqual(level_fit_adjust(80, "", "senior"), 80)           # unknown level: unchanged


def _dto(job_id, score, skills=("Python",)):
    return JobRecommendationDTO(job_id=job_id, title=f"Job {job_id}", company="Acme", location="Remote",
                                job_type="Full Time", category="Engineering", match_score=score,
                                matched_skills=list(skills), skill_gaps=[])


class RecommendationListTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("cand_quality", password="Str0ng-Passw0rd!x", is_candidate=True)
        CandidateProfile.objects.create(user=self.user, resume="resumes/cv.pdf")
        self.recruiter = User.objects.create_user("rec_quality", password="Str0ng-Passw0rd!x", is_recruiter=True)
        self.job = Job.objects.create(recruiter=self.recruiter, title="Python Developer", description="Python.",
                                      category="Engineering", pay_amount=1)
        self.svc = JobRecommendationService(pipeline=mock.Mock())

    def _run(self, recs):
        with mock.patch.object(self.svc, "_parse_candidate_resume", return_value=("t", None, None, None)), \
             mock.patch.object(self.svc, "_score_jobs", return_value=recs):
            return self.svc.get_recommendations(self.user, min_match=50, force_refresh=True)

    def test_no_unrelated_padding_below_threshold(self):
        # Regression: an accountant was shown five unrelated tech jobs at ~13% to fill the list.
        resp = self._run([_dto(1, 14, skills=()), _dto(2, 13, skills=()), _dto(3, 20)])
        self.assertEqual(resp.results, [])

    def test_near_misses_sharing_a_skill_still_fill_the_top_five(self):
        resp = self._run([_dto(1, 70), _dto(2, 40), _dto(3, 30, skills=()), _dto(4, 26)])
        self.assertEqual([r.job_id for r in resp.results], [1, 2, 4])

    def test_edited_or_deleted_job_invalidates_cached_results(self):
        with mock.patch.object(self.svc, "_parse_candidate_resume", return_value=("t", None, None, None)), \
             mock.patch.object(self.svc, "_score_jobs", return_value=[_dto(self.job.id, 80)]) as score:
            self.svc.get_recommendations(self.user)
            self.svc.get_recommendations(self.user)
            self.assertEqual(score.call_count, 1)  # second call served from cache
            self.job.description = "Python and Django."
            with self.captureOnCommitCallbacks(execute=True):  # invalidation runs on commit
                self.job.save()
            self.svc.get_recommendations(self.user)
            self.assertEqual(score.call_count, 2)  # edit bumped the catalog version
            with self.captureOnCommitCallbacks(execute=True):
                self.job.delete()
            self.svc.get_recommendations(self.user)
        self.assertEqual(score.call_count, 2)  # no eligible jobs left: nothing to score


class ScoreJobsDedupTests(TestCase):
    def test_same_posting_twice_is_shown_once_and_chips_do_not_repeat(self):
        svc = JobRecommendationService(pipeline=mock.Mock())
        job = SimpleNamespace(id=1, recruiter_id=7, title="Backend Engineer", description="Python  and Django",
                              category="Eng", location_type="Remote", job_type="Full Time", pay_amount=None,
                              pay_mode="Monthly", recruiter=SimpleNamespace(username="r", recruiter_profile=None))
        copy = SimpleNamespace(**{**job.__dict__, "id": 2, "description": "Python and  Django"})
        doc = JobDocument(raw_text="", clean_text="")
        doc.required_skill_candidates = ["Django", "django", "CI/CD"]
        doc.preferred_skill_candidates = []
        prepared = recommendations._PreparedRecommendationJob(job, "python django", doc, "text")
        with mock.patch.object(svc, "_prepare_job", return_value=prepared) as prep, \
             mock.patch.object(svc, "_job_embeddings", return_value=[None, None]), \
             mock.patch.object(svc, "_score_prepared_job", wraps=svc._score_prepared_job):
            svc.pipeline.reranker.score_pairs.return_value = [0.0]
            svc.pipeline.ranker.score.return_value = 70
            svc.pipeline.feature_extractor.extract.return_value = None
            resume_doc = SimpleNamespace(skill_candidates=["Django", "CI/CD"], seniority_label="")
            out = svc._score_jobs([job, copy], "resume", resume_doc, None, None)
        self.assertEqual(prep.call_count, 1)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].matched_skills, ["Django", "CI/CD"])


class MatchReasonTruthTests(TestCase):
    def test_partial_skill_is_a_gap_not_a_match(self):
        from application.ai.recommendations import _is_partial_match

        self.assertTrue(_is_partial_match("Django REST Framework", "Django"))
        self.assertTrue(_is_partial_match("Tailwind CSS", "Css"))
        self.assertTrue(_is_partial_match("Argo CD", "Cd"))
        self.assertFalse(_is_partial_match("Django", "Django"))
        self.assertFalse(_is_partial_match("React or Vue", "React"))
        self.assertFalse(_is_partial_match("CI/CD", "Ci"))
        self.assertFalse(_is_partial_match("Python", None))


class WarmCatalogTests(TestCase):
    def test_warms_only_open_jobs_in_batches(self):
        from datetime import timedelta

        from django.utils import timezone

        rec = User.objects.create_user("rec_warm", password="Str0ng-Passw0rd!x", is_recruiter=True)
        for i in range(3):
            Job.objects.create(recruiter=rec, title=f"Job {i}", description="Python.", category="Eng", pay_amount=1)
        Job.objects.create(recruiter=rec, title="Old", description="x", category="Eng", pay_amount=1,
                           expires_at=timezone.now() - timedelta(days=1))
        Job.objects.create(recruiter=rec, title="Off", description="x", category="Eng", pay_amount=1, is_active=False)
        with mock.patch.object(JobRecommendationService, "_prepare_job", side_effect=lambda job: job) as prep, \
             mock.patch.object(JobRecommendationService, "_job_embeddings") as emb, \
             mock.patch.object(recommendations, "warm_skill_embeddings") as skills, \
             mock.patch.object(recommendations, "_catalog_skill_strings", return_value=["python"]):
            self.assertEqual(recommendations.warm_job_catalog(), 3)
        self.assertEqual(prep.call_count, 3)
        self.assertEqual(emb.call_count, 1)
        self.assertEqual(skills.call_count, 1)  # job skill strings embedded in one go
