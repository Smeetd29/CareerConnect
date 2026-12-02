from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from .models import Job

User = get_user_model()

class JobCRUDAndOwnershipTests(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.recruiter_a = User.objects.create_user(
            username="recruiter_a",
            email="a@example.com",
            password="SecurePassword123!",
            is_recruiter=True,
        )
        self.recruiter_b = User.objects.create_user(
            username="recruiter_b",
            email="b@example.com",
            password="SecurePassword123!",
            is_recruiter=True,
        )
        self.candidate = User.objects.create_user(
            username="candidate_user",
            email="cand@example.com",
            password="SecurePassword123!",
            is_candidate=True,
        )

        self.job_a = Job.objects.create(
            recruiter=self.recruiter_a,
            title="Backend Engineer",
            category="Engineering",
            job_type="Full Time",
            location_type="Remote",
            pay_amount=90000,
            pay_mode="Monthly",
            description="Build robust APIs in Python and Django.",
            is_active=True,
        )

    def test_anonymous_can_list_jobs(self):
        response = self.client.get("/api/jobs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data), 1)

    def test_anonymous_cannot_create_job(self):
        payload = {"title": "New Job", "description": "Test", "category": "Engineering"}
        response = self.client.post("/api/jobs/", payload, format="json")
        self.assertIn(response.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

    def test_anonymous_cannot_update_or_delete_job(self):
        patch_res = self.client.patch(f"/api/jobs/{self.job_a.id}/", {"title": "Anon Hack"}, format="json")
        self.assertIn(patch_res.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])
        del_res = self.client.delete(f"/api/jobs/{self.job_a.id}/")
        self.assertIn(del_res.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

    def test_candidate_cannot_create_job(self):
        self.client.force_authenticate(user=self.candidate)
        payload = {"title": "New Job", "description": "Test", "category": "Engineering"}
        response = self.client.post("/api/jobs/", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_candidate_cannot_update_or_delete_job(self):
        self.client.force_authenticate(user=self.candidate)
        patch_res = self.client.patch(f"/api/jobs/{self.job_a.id}/", {"title": "Cand Hack"}, format="json")
        self.assertEqual(patch_res.status_code, status.HTTP_403_FORBIDDEN)
        del_res = self.client.delete(f"/api/jobs/{self.job_a.id}/")
        self.assertEqual(del_res.status_code, status.HTTP_403_FORBIDDEN)

    def test_recruiter_can_create_job(self):
        self.client.force_authenticate(user=self.recruiter_a)
        payload = {
            "title": "Frontend Engineer",
            "category": "Engineering",
            "job_type": "Full Time",
            "location_type": "Remote",
            "pay_amount": 85000,
            "pay_mode": "Monthly",
            "description": "React and TypeScript experience required.",
        }
        response = self.client.post("/api/jobs/", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        new_job = Job.objects.get(id=response.data["id"])
        self.assertEqual(new_job.recruiter, self.recruiter_a)

    def test_recruiter_cannot_update_another_recruiters_job(self):
        self.client.force_authenticate(user=self.recruiter_b)
        response = self.client.patch(
            f"/api/jobs/{self.job_a.id}/",
            {"title": "Hacked Title"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.job_a.refresh_from_db()
        self.assertEqual(self.job_a.title, "Backend Engineer")

    def test_recruiter_cannot_put_update_another_recruiters_job(self):
        self.client.force_authenticate(user=self.recruiter_b)
        full_payload = {
            "title": "Hacked Full Title",
            "description": "Malicious override",
            "category": "Engineering",
            "job_type": "Full Time",
            "location_type": "Remote",
            "pay_amount": 1000,
            "pay_mode": "Monthly",
        }
        response = self.client.put(f"/api/jobs/{self.job_a.id}/", full_payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.job_a.refresh_from_db()
        self.assertEqual(self.job_a.title, "Backend Engineer")

    def test_recruiter_cannot_delete_another_recruiters_job(self):
        self.client.force_authenticate(user=self.recruiter_b)
        response = self.client.delete(f"/api/jobs/{self.job_a.id}/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(Job.objects.filter(id=self.job_a.id).exists())

    def test_recruiter_can_update_own_job(self):
        self.client.force_authenticate(user=self.recruiter_a)
        response = self.client.patch(
            f"/api/jobs/{self.job_a.id}/",
            {"title": "Lead Backend Engineer"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.job_a.refresh_from_db()
        self.assertEqual(self.job_a.title, "Lead Backend Engineer")

    def test_recruiter_can_delete_own_job(self):
        self.client.force_authenticate(user=self.recruiter_a)
        response = self.client.delete(f"/api/jobs/{self.job_a.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(Job.objects.filter(id=self.job_a.id).exists())

class JobFilterAndSaveTests(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.recruiter_a = User.objects.create_user(
            username="recruiter_main",
            email="rec_main@example.com",
            password="SecurePassword123!",
            is_recruiter=True,
        )
        self.recruiter_b = User.objects.create_user(
            username="recruiter_second",
            email="rec_sec@example.com",
            password="SecurePassword123!",
            is_recruiter=True,
        )
        self.candidate = User.objects.create_user(
            username="candidate_main",
            email="cand_main@example.com",
            password="SecurePassword123!",
            is_candidate=True,
        )

        now = timezone.now()
        self.active_job_a = Job.objects.create(
            recruiter=self.recruiter_a,
            title="Python Cloud Engineer",
            category="Engineering",
            job_type="Full Time",
            location_type="Remote",
            pay_amount=100000,
            pay_mode="Monthly",
            description="Python, AWS, and Docker.",
            is_active=True,
            expires_at=now + timedelta(days=30),
        )
        self.active_job_b = Job.objects.create(
            recruiter=self.recruiter_b,
            title="DevOps Specialist",
            category="Engineering",
            job_type="Full Time",
            location_type="Remote",
            pay_amount=110000,
            pay_mode="Monthly",
            description="Kubernetes, CI/CD, Terraform.",
            is_active=True,
            expires_at=now + timedelta(days=30),
        )
        self.expired_job = Job.objects.create(
            recruiter=self.recruiter_a,
            title="Old Job",
            category="Engineering",
            job_type="Full Time",
            location_type="Remote",
            pay_amount=50000,
            pay_mode="Monthly",
            description="Expired position.",
            is_active=True,
            expires_at=now - timedelta(days=1),
        )

    def test_expired_jobs_excluded_from_public_list(self):
        response = self.client.get("/api/jobs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        job_ids = [j["id"] for j in response.data]
        self.assertIn(self.active_job_a.id, job_ids)
        self.assertNotIn(self.expired_job.id, job_ids)

    def test_search_jobs(self):
        response = self.client.get("/api/jobs/?search=Cloud")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], self.active_job_a.id)

    def test_manage_query_isolates_recruiters(self):
        self.client.force_authenticate(user=self.recruiter_a)
        response = self.client.get("/api/jobs/?manage=true")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        job_ids = [j["id"] for j in response.data]
        self.assertIn(self.active_job_a.id, job_ids)
        self.assertNotIn(self.active_job_b.id, job_ids)

    def test_candidate_save_and_retrieve_job(self):
        self.client.force_authenticate(user=self.candidate)
        save_res = self.client.post("/api/saved-jobs/", {"job": self.active_job_a.id}, format="json")
        self.assertEqual(save_res.status_code, status.HTTP_201_CREATED)

        list_res = self.client.get("/api/saved-jobs/")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_res.data), 1)
        self.assertEqual(list_res.data[0]["job"], self.active_job_a.id)

    def test_recruiter_cannot_save_jobs(self):
        self.client.force_authenticate(user=self.recruiter_a)
        save_res = self.client.post("/api/saved-jobs/", {"job": self.active_job_a.id}, format="json")
        self.assertEqual(save_res.status_code, status.HTTP_403_FORBIDDEN)


class CandidateJobFilterTests(TestCase):
    """Chips in the candidate filter panel: several work modes / job types, salary, categories."""

    def setUp(self):
        from rest_framework.test import APIClient
        from users.models import User as U

        self.client = APIClient()
        rec = U.objects.create_user("filter_rec", password="Str0ng-Passw0rd!x", is_recruiter=True)
        mk = lambda title, **kw: Job.objects.create(
            recruiter=rec, title=title, category=kw.pop("category", "Engineering"), pay_amount=kw.pop("pay", 50000),
            description=kw.pop("description", f"{title}. Python and SQL."), **kw)
        self.remote = mk("Senior Backend Engineer", location_type="Remote", job_type="Full Time",
                         description="Senior Backend Engineer. 6+ years of Python experience required.")
        self.hybrid = mk("Junior Frontend Developer", location_type="Hybrid", job_type="Contract",
                         description="Junior Frontend Developer. 0-1 years. React.", category="Frontend")
        self.onsite = mk("Data Science Intern", location_type="Onsite", job_type="Part Time", pay=15000,
                         description="Data Science Intern for students. Python.", category="Data")

    def titles(self, query):
        r = self.client.get(f"/api/jobs/?{query}")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        return {j["title"] for j in (data.get("results", data) if isinstance(data, dict) else data)}

    def test_several_work_modes_and_job_types(self):
        self.assertEqual(self.titles("location_type=Remote,Hybrid"), {self.remote.title, self.hybrid.title})
        self.assertEqual(self.titles("job_type=Part Time"), {self.onsite.title})
        self.assertEqual(self.titles("location_type=Remote&job_type=Contract"), set())

    def test_min_pay(self):
        self.assertEqual(self.titles("min_pay=30000"), {self.remote.title, self.hybrid.title})
        self.assertEqual(len(self.titles("min_pay=abc")), 3)  # bad value ignored, not a 500

    def test_categories_endpoint(self):
        r = self.client.get("/api/jobs/categories/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual({c["name"] for c in r.json()}, {"Engineering", "Frontend", "Data"})


class JobListQueryCountTests(TestCase):
    """Regression: the job list ran 3 extra queries per job (recruiter, recruiter profile, is_saved),
    about 600 queries for the 200-job catalogue, so the candidate page took 1-2 s to show jobs."""

    def setUp(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from users.models import RecruiterProfile

        from .models import SavedJob

        self.capture = lambda: CaptureQueriesContext(connection)
        self.client = APIClient()
        self.candidate = User.objects.create_user("qc_cand", password="Str0ng-Passw0rd!x", is_candidate=True)
        self.recruiters = []
        for i in range(3):
            rec = User.objects.create_user(f"qc_rec{i}", password="Str0ng-Passw0rd!x", is_recruiter=True)
            profile, _ = RecruiterProfile.objects.get_or_create(user=rec)
            profile.company_name = f"Company {i}"
            profile.save()
            self.recruiters.append(rec)
        self.saved = self.add_jobs(3)[0]
        SavedJob.objects.create(user=self.candidate, job=self.saved)

    def add_jobs(self, n):
        start = Job.objects.count()
        return [Job.objects.create(recruiter=self.recruiters[(start + i) % 3], title=f"Job {start + i}",
                                   category="Engineering", pay_amount=1000, description="Python.")
                for i in range(n)]

    def list_jobs(self):
        with self.capture() as q:
            r = self.client.get("/api/jobs/")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        return (data.get("results", data) if isinstance(data, dict) else data), len(q)

    def test_query_count_does_not_grow_with_jobs(self):
        for authenticated in (False, True):
            if authenticated:
                self.client.force_authenticate(self.candidate)
            _, few = self.list_jobs()
            self.add_jobs(20)
            jobs, many = self.list_jobs()
            self.assertEqual(few, many, f"authenticated={authenticated}: queries grew from {few} to {many}")
            self.assertLessEqual(many, 6)
            self.assertTrue(all(j["recruiter_name"].startswith("Company ") for j in jobs))

    def test_is_saved_and_recruiter_name_still_correct(self):
        self.client.force_authenticate(self.candidate)
        jobs, _ = self.list_jobs()
        saved = {j["id"] for j in jobs if j["is_saved"]}
        self.assertEqual(saved, {self.saved.id})
        self.client.force_authenticate(None)
        jobs, _ = self.list_jobs()
        self.assertFalse(any(j["is_saved"] for j in jobs))

    def test_saved_jobs_list_query_count(self):
        from .models import SavedJob
        self.client.force_authenticate(self.candidate)
        with self.capture() as q1:
            self.client.get("/api/saved-jobs/")
        for job in self.add_jobs(5):
            SavedJob.objects.create(user=self.candidate, job=job)
        with self.capture() as q2:
            r = self.client.get("/api/saved-jobs/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(q1), len(q2))
        self.assertTrue(all(item["job_details"]["is_saved"] for item in r.json()))
