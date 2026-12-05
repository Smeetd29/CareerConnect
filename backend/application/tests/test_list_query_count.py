"""Regression: the application lists ran ~5 queries per row (job recruiter, company profile,
candidate, candidate profile, status history). They must cost the same with 1, 20 or 200 rows,
and still return only the caller's own, non-archived applications, newest first."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from application.models import Application, ApplicationStatusLog
from jobs.models import Job
from users.models import CandidateProfile, RecruiterProfile

User = get_user_model()
SIZES = (1, 20, 200)


class ApplicationListQueryCountTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.now = timezone.now()
        self.seq = 0
        self.rec_a = self._user("qc_rec_a", recruiter=True)
        self.rec_b = self._user("qc_rec_b", recruiter=True)
        self.cand_a = self._user("qc_cand_a", candidate=True)
        self.cand_b = self._user("qc_cand_b", candidate=True)
        self.job_a = self._jobs(self.rec_a, 1)[0]
        self.job_b = self._jobs(self.rec_b, 1)[0]
        # Noise that must never show up: another recruiter's applicant, another candidate's
        # application, and archived applications on both sides.
        self.other_rec_app = self._apps([(self.cand_b, self.job_b)])[0]
        self.archived_on_job_a = self._apps([(self._user("qc_archived", candidate=True), self.job_a)], archived=True)[0]
        self.archived_of_cand_a = self._apps([(self.cand_a, self.job_b)], archived=True)[0]

    # ---- data helpers (bulk inserts: no signals, no files written) ----
    def _user(self, name, candidate=False, recruiter=False):
        u = User.objects.create_user(name, email=f"{name}@example.com", password="Str0ng-Passw0rd!x",
                                     is_candidate=candidate, is_recruiter=recruiter)
        if candidate:
            CandidateProfile.objects.get_or_create(user=u)
        if recruiter:
            profile, _ = RecruiterProfile.objects.get_or_create(user=u)
            profile.company_name = f"{name} Inc"
            profile.save()
        return u

    def _jobs(self, recruiter, n):
        start = Job.objects.count()
        return Job.objects.bulk_create(
            Job(recruiter=recruiter, title=f"Job {start + i}", pay_amount=1000, category="Engineering",
                description="Python.") for i in range(n))

    def _apps(self, pairs, archived=False):
        apps = Application.objects.bulk_create(
            Application(job=job, candidate=cand, full_name=cand.username, email=cand.email, phone_number="1",
                        university_name="U", university_country="X", academic_level="UG", stream="CS",
                        current_year="4", graduation_year=2026, major="CS", grading_system="GPA",
                        overall_grade="4", skills="python", area_of_interest="ml",
                        linkedin_profile="https://linkedin.com/in/x", work_authorization_country="X",
                        resume_snapshot=f"resumes/{cand.username}.pdf", status="PENDING",
                        archived_at=self.now if archived else None)
            for cand, job in pairs)
        for app in apps:  # distinct applied_at so the order is well defined
            self.seq += 1
            Application.objects.filter(pk=app.pk).update(applied_at=self.now - timedelta(minutes=self.seq))
        ApplicationStatusLog.objects.bulk_create(
            ApplicationStatusLog(application=app, old_status=old, new_status=new)
            for app in apps for old, new in (("", "PENDING"), ("PENDING", "REVIEWING")))
        return apps

    def _add_applicants_to_job_a(self, n):
        new = User.objects.bulk_create(
            User(username=f"qc_applicant_{self.seq}_{i}", email=f"a{self.seq}_{i}@example.com", is_candidate=True)
            for i in range(n))
        CandidateProfile.objects.bulk_create(CandidateProfile(user=u) for u in new)
        self._apps([(u, self.job_a) for u in new])

    def _add_applications_of_cand_a(self, n):
        self._apps([(self.cand_a, job) for job in self._jobs(self.rec_a, n)])

    def _list(self, user):
        self.client.force_authenticate(user)
        with CaptureQueriesContext(connection) as q:
            r = self.client.get("/api/applications/")
        self.assertEqual(r.status_code, 200)
        return r.json(), len(q)

    # ---- checks ----
    def _check(self, user, grow, expected_qs):
        counts = {}
        total = 0
        for size in SIZES:
            grow(size - total)
            total = size
            data, counts[size] = self._list(user)
            expected = list(expected_qs().order_by("-applied_at").values_list("id", flat=True))
            self.assertEqual(len(expected), size)
            self.assertEqual([a["id"] for a in data], expected)  # own, non-archived, newest first
        self.assertEqual(len(set(counts.values())), 1, f"query count changed with size: {counts}")
        self.assertLessEqual(counts[1], 4, counts)
        return data

    def test_recruiter_applicant_list(self):
        data = self._check(self.rec_a, self._add_applicants_to_job_a,
                           lambda: Application.objects.filter(job__recruiter=self.rec_a, archived_at__isnull=True))
        ids = {a["id"] for a in data}
        self.assertNotIn(self.other_rec_app.id, ids)
        self.assertNotIn(self.archived_on_job_a.id, ids)
        first = data[0]
        self.assertEqual(first["company_name"], "qc_rec_a Inc")
        self.assertEqual(first["job_details"]["company"], "qc_rec_a Inc")
        self.assertEqual([h["new_status"] for h in first["status_history"]], ["REVIEWING", "PENDING"])
        self.assertTrue(first["candidate_details"]["username"].startswith("qc_applicant_"))
        self.assertIn("candidate_profile", first["candidate_details"])
        self.assertEqual(first["resume_url"], f"/api/applications/{first['id']}/resume/")

    def test_candidate_my_applications_list(self):
        data = self._check(self.cand_a, self._add_applications_of_cand_a,
                           lambda: Application.objects.filter(candidate=self.cand_a, archived_at__isnull=True))
        ids = {a["id"] for a in data}
        self.assertNotIn(self.other_rec_app.id, ids)
        self.assertNotIn(self.archived_of_cand_a.id, ids)
        self.assertTrue(all(a["candidate"] == self.cand_a.id for a in data))
        self.assertEqual([h["new_status"] for h in data[0]["status_history"]], ["REVIEWING", "PENDING"])

    def test_cannot_open_other_or_archived_applications(self):
        self.client.force_authenticate(self.rec_a)
        self.assertEqual(self.client.get(f"/api/applications/{self.other_rec_app.id}/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/applications/{self.archived_on_job_a.id}/").status_code, 404)
        self.client.force_authenticate(self.cand_a)
        self.assertEqual(self.client.get(f"/api/applications/{self.other_rec_app.id}/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/applications/{self.archived_of_cand_a.id}/").status_code, 404)
