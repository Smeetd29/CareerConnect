"""URL-tampering / access-control (IDOR) test-suite.

Two candidates (A, B) and two recruiters (A, B). Every test asserts the
*secure* behaviour, so a failing test == a reproducible vulnerability.

Side effects are isolated: media goes to a temp dir, FAISS rebuilds and
agent Celery tasks are mocked so nothing touches backend/data or the LLM.
"""
import base64
import shutil
import tempfile
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from agents.models import AgentAction, AgentRun, InterviewSlotProposal
from application.models import Application, InteractionEvent
from jobs.models import Job, SavedJob
from users.models import CandidateProfile, RecruiterProfile

User = get_user_model()
PASSWORD = "Str0ng-Passw0rd!x"
DENIED = (401, 403, 404)
UNAUTH = (401, 403)

_TMP_MEDIA = tempfile.mkdtemp(prefix="cc_acl_media_")
_TMP_FAISS = tempfile.mkdtemp(prefix="cc_acl_faiss_")


def _pdf(name="cv.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4\n% test resume\n", content_type="application/pdf")


@override_settings(
    MEDIA_ROOT=_TMP_MEDIA,
    FAISS_INDEX_DIR=_TMP_FAISS,
    USE_S3_STORAGE=False,
    PILOT_INVITE_ONLY=False,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],  # test speed only
)
class AccessControlBase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_TMP_MEDIA, ignore_errors=True)
        shutil.rmtree(_TMP_FAISS, ignore_errors=True)

    def setUp(self):
        cache.clear()
        from agents import tasks as agent_tasks
        from application.ai import tasks as ai_tasks
        for target, attr in (
            (agent_tasks.run_screening_agent, "delay"),
            (agent_tasks.run_scheduling_agent, "delay"),
            (ai_tasks.rebuild_faiss_index_task, "delay"),
        ):
            p = mock.patch.object(target, attr, return_value=None)
            p.start()
            self.addCleanup(p.stop)

        self.cand_a = self._user("cand_a", candidate=True)
        self.cand_b = self._user("cand_b", candidate=True)
        self.rec_a = self._user("rec_a", recruiter=True)
        self.rec_b = self._user("rec_b", recruiter=True)

        self.job_a = self._job(self.rec_a, "Job A (active)")
        self.job_a_hidden = self._job(self.rec_a, "Job A (inactive draft)", is_active=False)
        self.job_b = self._job(self.rec_b, "Job B (active)")

        self.app_a = self._app(self.cand_a, self.job_a)          # cand A -> rec A's job
        self.app_b = self._app(self.cand_b, self.job_b)          # cand B -> rec B's job
        self.saved_a = SavedJob.objects.create(user=self.cand_a, job=self.job_b)

        self.client = APIClient()

    # ---- helpers -------------------------------------------------------
    def _user(self, name, candidate=False, recruiter=False):
        u = User.objects.create_user(
            username=name, email=f"{name}@example.com", password=PASSWORD,
            is_candidate=candidate, is_recruiter=recruiter,
        )
        if candidate:
            CandidateProfile.objects.create(user=u)
        if recruiter:
            RecruiterProfile.objects.create(user=u, company_name=f"{name} Inc")
        return u

    def _job(self, recruiter, title, is_active=True):
        return Job.objects.create(
            recruiter=recruiter, title=title, pay_amount=1000, category="Engineering",
            description="desc", is_active=is_active,
        )

    def _app(self, cand, job, status="PENDING", resume=None):
        return Application.objects.create(
            job=job, candidate=cand, full_name=cand.username, email=cand.email,
            phone_number="123", university_name="U", university_country="X",
            academic_level="UG", stream="CS", current_year="4", graduation_year=2026,
            major="CS", grading_system="GPA", overall_grade="4", skills="python",
            area_of_interest="ml", linkedin_profile="https://linkedin.com/in/x",
            referral_source="web", work_authorization_country="X",
            resume_snapshot=resume or _pdf(f"{cand.username}.pdf"), status=status,
        )

    def _app_payload(self, job):
        return {
            "job": job.id, "full_name": "x", "email": "x@example.com", "phone_number": "1",
            "university_name": "U", "university_country": "X", "academic_level": "UG",
            "stream": "CS", "current_year": "4", "graduation_year": 2026, "major": "CS",
            "grading_system": "GPA", "overall_grade": "4", "skills": "py",
            "area_of_interest": "ml", "linkedin_profile": "https://linkedin.com/in/x",
            "referral_source": "web", "work_authorization_country": "X",
        }

    def as_(self, user):
        self.client.logout()
        if user is not None:
            self.client.force_login(user)
        return self.client

    def _agent_action(self, agent_type, user, job, object_id, payload):
        run = AgentRun.objects.create(agent_type=agent_type, user=user, trigger="manual")
        return AgentAction.objects.create(
            run=run, agent_type=agent_type, user=user, job=job, object_id=object_id,
            action_type="test", payload=payload, status="pending",
        )


# =========================================================================
# 1. Logged-out user
# =========================================================================
class AnonymousAccessTests(AccessControlBase):
    def test_anon_cannot_list_applications(self):
        self.assertIn(self.as_(None).get("/api/applications/").status_code, UNAUTH)

    def test_anon_cannot_read_application(self):
        self.assertIn(self.as_(None).get(f"/api/applications/{self.app_a.id}/").status_code, UNAUTH)

    def test_anon_cannot_download_resume(self):
        self.assertIn(self.as_(None).get(f"/api/applications/{self.app_a.id}/resume/").status_code, UNAUTH)

    def test_anon_cannot_read_profile(self):
        self.assertIn(self.as_(None).get("/api/profile/").status_code, UNAUTH)

    def test_anon_cannot_create_job(self):
        r = self.as_(None).post("/api/jobs/", {"title": "x"}, format="json")
        self.assertIn(r.status_code, UNAUTH)

    def test_anon_cannot_list_saved_jobs(self):
        self.assertIn(self.as_(None).get("/api/saved-jobs/").status_code, UNAUTH)

    def test_anon_cannot_read_interaction_events(self):
        self.assertIn(self.as_(None).get("/api/interactions/events/").status_code, UNAUTH)

    def test_anon_cannot_use_agents_api(self):
        for url in ("/api/agents/auto-apply/pending/", "/api/agents/screening/queue/",
                    "/api/agents/digest/settings/", "/api/agents/auto-apply/settings/"):
            with self.subTest(url=url):
                self.assertIn(self.as_(None).get(url).status_code, UNAUTH)

    def test_anon_cannot_get_recommendations(self):
        self.assertIn(self.as_(None).get("/api/ai/recommendations/").status_code, UNAUTH)

    def test_anon_cannot_see_inactive_job_by_id(self):
        self.assertEqual(self.as_(None).get(f"/api/jobs/{self.job_a_hidden.id}/").status_code, 404)

    def test_anon_admin_redirects_to_login(self):
        r = self.as_(None).get("/admin/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/admin/login/", r["Location"])

    @override_settings(DEBUG=False, METRICS_TOKEN="")
    def test_anon_cannot_read_prometheus_metrics(self):
        r = self.as_(None).get("/metrics")
        self.assertIn(r.status_code, (401, 403, 404),
                      "/metrics is publicly readable (internal request/DB/model metrics)")

    @override_settings(DEBUG=False, METRICS_TOKEN="s3cret-token")
    def test_metrics_requires_correct_bearer_token(self):
        c = self.as_(None)
        self.assertEqual(c.get("/metrics", HTTP_AUTHORIZATION="Bearer wrong").status_code, 404)
        self.assertEqual(c.get("/metrics", HTTP_AUTHORIZATION="Bearer s3cret-token").status_code, 200)

    @override_settings(DEBUG=False)
    def test_logged_in_candidate_cannot_read_metrics(self):
        self.assertEqual(self.as_(self.cand_a).get("/metrics").status_code, 404)

    def test_readyz_does_not_leak_internal_errors(self):
        broken = mock.Mock()
        broken.cursor.side_effect = Exception("password authentication failed for user secret")
        with mock.patch("job.health.connection", broken):
            r = self.as_(None).get("/readyz")
        self.assertNotIn(b"password authentication failed", r.content,
                         "/readyz echoes raw DB exception text to anonymous callers")


# =========================================================================
# 2. Role boundaries (candidate typing recruiter URLs and vice versa)
# =========================================================================
class RoleBoundaryTests(AccessControlBase):
    def test_candidate_cannot_create_job(self):
        r = self.as_(self.cand_a).post("/api/jobs/", {"title": "x", "pay_amount": 1, "category": "c", "description": "d"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_candidate_cannot_update_status_of_own_application(self):
        r = self.as_(self.cand_a).patch(f"/api/applications/{self.app_a.id}/", {"status": "HIRED"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.app_a.refresh_from_db()
        self.assertEqual(self.app_a.status, "PENDING")

    def test_candidate_cannot_summarize(self):
        r = self.as_(self.cand_a).post(f"/api/applications/{self.app_a.id}/summarize/")
        self.assertEqual(r.status_code, 403)

    def test_candidate_manage_flag_does_not_expose_drafts(self):
        data = self.as_(self.cand_a).get("/api/jobs/?manage=1").json()
        rows = data.get("results", data) if isinstance(data, dict) else data
        ids = [j["id"] for j in rows]
        self.assertNotIn(self.job_a_hidden.id, ids)

    def test_candidate_sees_no_screening_queue(self):
        self._agent_action("screening", self.cand_a, self.job_a, self.app_a.id, {"decision": "reject"})
        r = self.as_(self.cand_a).get("/api/agents/screening/queue/")
        self.assertTrue(r.status_code in (403, 404) or r.json() == [])

    def test_candidate_cannot_admin(self):
        r = self.as_(self.cand_a).get("/admin/")
        self.assertEqual(r.status_code, 302)

    def test_recruiter_cannot_apply(self):
        r = self.as_(self.rec_a).post("/api/applications/", self._app_payload(self.job_b))
        self.assertEqual(r.status_code, 403)

    def test_recruiter_cannot_get_candidate_recommendations(self):
        self.assertEqual(self.as_(self.rec_a).get("/api/ai/recommendations/").status_code, 403)

    def test_recruiter_cannot_save_jobs(self):
        self.assertEqual(self.as_(self.rec_a).get("/api/saved-jobs/").status_code, 403)

    def test_profile_patch_cannot_escalate_role_or_staff(self):
        self.as_(self.cand_a).patch("/api/profile/", {"is_recruiter": True, "is_staff": True, "is_superuser": True}, format="json")
        self.cand_a.refresh_from_db()
        self.assertFalse(self.cand_a.is_recruiter or self.cand_a.is_staff or self.cand_a.is_superuser)


# =========================================================================
# 3. Candidate-vs-candidate IDOR
# =========================================================================
class CandidateIDORTests(AccessControlBase):
    def test_positive_control_owner_can_read_own(self):
        c = self.as_(self.cand_a)
        self.assertEqual(c.get(f"/api/applications/{self.app_a.id}/").status_code, 200)
        self.assertEqual(c.get(f"/api/applications/{self.app_a.id}/resume/").status_code, 200)

    def test_candidate_b_cannot_read_a_application(self):
        self.assertEqual(self.as_(self.cand_b).get(f"/api/applications/{self.app_a.id}/").status_code, 404)

    def test_candidate_b_cannot_download_a_resume(self):
        self.assertEqual(self.as_(self.cand_b).get(f"/api/applications/{self.app_a.id}/resume/").status_code, 404)

    def test_candidate_b_list_does_not_include_a(self):
        data = self.as_(self.cand_b).get("/api/applications/").json()
        rows = data.get("results", data) if isinstance(data, dict) else data
        self.assertNotIn(self.app_a.id, [a["id"] for a in rows])

    def test_candidate_b_cannot_edit_a_application(self):
        r = self.as_(self.cand_b).patch(f"/api/applications/{self.app_a.id}/", {"cover_letter": "pwn"}, format="json")
        self.assertIn(r.status_code, DENIED)
        self.app_a.refresh_from_db()
        self.assertNotEqual(self.app_a.cover_letter, "pwn")

    def test_candidate_b_cannot_delete_a_application(self):
        r = self.as_(self.cand_b).delete(f"/api/applications/{self.app_a.id}/")
        self.assertIn(r.status_code, DENIED)
        self.assertTrue(Application.objects.filter(id=self.app_a.id).exists())

    def test_candidate_b_cannot_summarize_a(self):
        self.assertIn(self.as_(self.cand_b).post(f"/api/applications/{self.app_a.id}/summarize/").status_code, DENIED)

    def test_candidate_b_cannot_read_or_delete_a_saved_job(self):
        c = self.as_(self.cand_b)
        self.assertEqual(c.get(f"/api/saved-jobs/{self.saved_a.id}/").status_code, 404)
        c.delete(f"/api/saved-jobs/{self.saved_a.id}/")
        self.assertTrue(SavedJob.objects.filter(id=self.saved_a.id).exists())

    def test_candidate_b_cannot_approve_reject_edit_a_autoapply(self):
        draft = self._app(self.cand_a, self.job_b, status="DRAFT")
        act = self._agent_action("auto_apply", self.cand_a, self.job_b, draft.id, {"score": 90})
        c = self.as_(self.cand_b)
        for suffix, body in (("approve", {}), ("reject", {}), ("edit-and-approve", {"cover_letter": "pwn"})):
            with self.subTest(suffix=suffix):
                self.assertEqual(c.post(f"/api/agents/auto-apply/{act.id}/{suffix}/", body, format="json").status_code, 404)
        act.refresh_from_db(); draft.refresh_from_db()
        self.assertEqual(act.status, "pending")
        self.assertEqual(draft.status, "DRAFT")

    def test_candidate_b_pending_list_excludes_a(self):
        draft = self._app(self.cand_a, self.job_b, status="DRAFT")
        self._agent_action("auto_apply", self.cand_a, self.job_b, draft.id, {"score": 90, "cover_letter": "secret"})
        self.assertEqual(self.as_(self.cand_b).get("/api/agents/auto-apply/pending/").json(), [])

    def test_candidate_b_cannot_read_a_interaction_events(self):
        InteractionEvent.objects.create(candidate=self.cand_a, job=self.job_a, event_type="job_view")
        data = self.as_(self.cand_b).get("/api/interactions/events/").json()
        self.assertEqual(data, [])

    def test_candidate_b_cannot_forge_event_as_a(self):
        r = self.as_(self.cand_b).post("/api/interactions/events/",
                                       {"candidate": self.cand_a.id, "job": self.job_a.id, "event_type": "job_view"},
                                       format="json")
        self.assertEqual(r.status_code, 400)

    def test_candidate_cannot_apply_to_inactive_job_by_id(self):
        payload = self._app_payload(self.job_a_hidden)
        payload["resume_snapshot"] = _pdf()
        r = self.as_(self.cand_b).post("/api/applications/", payload)
        self.assertEqual(r.status_code, 400, "Candidates can apply to inactive/draft jobs by guessing the job id")


# =========================================================================
# 4. Recruiter-vs-recruiter IDOR
# =========================================================================
class RecruiterIDORTests(AccessControlBase):
    def test_positive_control_owner_recruiter(self):
        c = self.as_(self.rec_a)
        self.assertEqual(c.get(f"/api/applications/{self.app_a.id}/").status_code, 200)
        resume = c.get(f"/api/applications/{self.app_a.id}/resume/")
        self.assertEqual(resume.status_code, 200)
        self.assertEqual(resume["Content-Type"], "application/pdf")
        r = c.patch(f"/api/applications/{self.app_a.id}/", {"status": "SHORTLISTED"}, format="json")
        self.assertEqual(r.status_code, 200)

    def test_recruiter_b_cannot_read_applicant_of_a(self):
        self.assertEqual(self.as_(self.rec_b).get(f"/api/applications/{self.app_a.id}/").status_code, 404)

    def test_recruiter_b_list_excludes_a_applicants(self):
        data = self.as_(self.rec_b).get("/api/applications/").json()
        rows = data.get("results", data) if isinstance(data, dict) else data
        self.assertNotIn(self.app_a.id, [a["id"] for a in rows])

    def test_recruiter_b_cannot_download_a_resume(self):
        self.assertEqual(self.as_(self.rec_b).get(f"/api/applications/{self.app_a.id}/resume/").status_code, 404)

    def test_recruiter_b_cannot_update_status_on_a_job(self):
        r = self.as_(self.rec_b).patch(f"/api/applications/{self.app_a.id}/", {"status": "REJECTED"}, format="json")
        self.assertIn(r.status_code, DENIED)
        self.app_a.refresh_from_db()
        self.assertEqual(self.app_a.status, "PENDING")

    def test_recruiter_b_cannot_delete_a_applicant(self):
        self.as_(self.rec_b).delete(f"/api/applications/{self.app_a.id}/")
        self.assertTrue(Application.objects.filter(id=self.app_a.id).exists())

    def test_recruiter_b_cannot_summarize_a_applicant(self):
        with mock.patch("application.views.analyze_resume") as m:
            r = self.as_(self.rec_b).post(f"/api/applications/{self.app_a.id}/summarize/")
            m.assert_not_called()
        self.assertIn(r.status_code, DENIED)

    def test_recruiter_b_cannot_edit_or_delete_a_job(self):
        c = self.as_(self.rec_b)
        r = c.patch(f"/api/jobs/{self.job_a.id}/", {"title": "pwned"}, format="json")
        self.assertIn(r.status_code, DENIED)
        c.delete(f"/api/jobs/{self.job_a.id}/")
        self.job_a.refresh_from_db()
        self.assertEqual(self.job_a.title, "Job A (active)")

    def test_recruiter_b_cannot_see_a_inactive_job(self):
        c = self.as_(self.rec_b)
        self.assertEqual(c.get(f"/api/jobs/{self.job_a_hidden.id}/").status_code, 404)
        data = c.get("/api/jobs/?manage=1").json()
        rows = data.get("results", data) if isinstance(data, dict) else data
        self.assertNotIn(self.job_a_hidden.id, [j["id"] for j in rows])

    def test_recruiter_b_cannot_approve_or_override_a_screening(self):
        act = self._agent_action("screening", self.cand_a, self.job_a, self.app_a.id, {"decision": "reject"})
        c = self.as_(self.rec_b)
        self.assertEqual(c.post(f"/api/agents/screening/{act.id}/approve/").status_code, 404)
        self.assertEqual(c.post(f"/api/agents/screening/{act.id}/override/", {"decision": "reject"}, format="json").status_code, 404)
        self.assertEqual(c.get("/api/agents/screening/queue/").json(), [])
        self.app_a.refresh_from_db()
        self.assertEqual(self.app_a.status, "PENDING")

    def test_recruiter_b_cannot_propose_interview_for_a_applicant(self):
        with mock.patch("agents.views.execute_scheduling_agent") as m:
            r = self.as_(self.rec_b).post("/api/agents/scheduling/propose/", {"application_id": self.app_a.id}, format="json")
            m.assert_not_called()
        self.assertEqual(r.status_code, 404)

    def test_recruiter_b_cannot_read_events_for_a_job(self):
        InteractionEvent.objects.create(candidate=self.cand_a, job=self.job_a, event_type="job_view")
        self.assertEqual(self.as_(self.rec_b).get(f"/api/interactions/events/?job_id={self.job_a.id}").json(), [])

    def test_recruiter_b_cannot_record_outcome_on_a_job(self):
        r = self.as_(self.rec_b).post("/api/interactions/events/",
                                      {"candidate": self.cand_a.id, "job": self.job_a.id, "event_type": "offer"},
                                      format="json")
        self.assertEqual(r.status_code, 400)


# =========================================================================
# 5. Interview booking magic links
# =========================================================================
class BookingTokenTests(AccessControlBase):
    def _proposal(self, **kw):
        slot = (timezone.now() + timedelta(days=2)).replace(microsecond=0).isoformat()
        p = InterviewSlotProposal.objects.create(
            application=self.app_a, proposed_slots=[{"datetime": slot}], magic_token="tok_" + "x" * 40, **kw)
        return p, slot

    def test_unknown_token_404(self):
        self.assertEqual(self.as_(None).get("/api/agents/schedule/not-a-real-token/").status_code, 404)

    def test_cannot_book_slot_that_was_not_offered(self):
        p, _ = self._proposal()
        rogue = (timezone.now() + timedelta(days=30)).replace(microsecond=0).isoformat()
        with mock.patch("agents.tools.send_email", return_value=None):
            r = self.as_(None).post(f"/api/agents/schedule/{p.magic_token}/confirm/", {"chosen_slot": rogue}, format="json")
        self.assertEqual(r.status_code, 400, "Booking accepts an arbitrary time not in proposed_slots")

    def test_expired_link_cannot_book(self):
        p, slot = self._proposal()
        InterviewSlotProposal.objects.filter(pk=p.pk).update(created_at=timezone.now() - timedelta(hours=73))
        r = self.as_(None).post(f"/api/agents/schedule/{p.magic_token}/confirm/", {"chosen_slot": slot}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_expired_link_does_not_disclose_details(self):
        p, _ = self._proposal()
        InterviewSlotProposal.objects.filter(pk=p.pk).update(created_at=timezone.now() - timedelta(hours=73))
        r = self.as_(None).get(f"/api/agents/schedule/{p.magic_token}/")
        self.assertIn(r.status_code, (404, 410), "Expired booking link still returns candidate name/job details")


# =========================================================================
# 6. Authentication bypasses
# =========================================================================
class AuthBypassTests(AccessControlBase):
    def _basic(self, user, pw=PASSWORD):
        return {"HTTP_AUTHORIZATION": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}

    @override_settings(PILOT_INVITE_ONLY=True, PILOT_INVITED_EMAILS=frozenset({"someone@else.com"}))
    def test_invite_only_cannot_be_bypassed_via_login(self):
        r = APIClient().post("/api/login/", {"username": "cand_a", "password": PASSWORD}, format="json")
        self.assertEqual(r.status_code, 401)

    @override_settings(PILOT_INVITE_ONLY=True, PILOT_INVITED_EMAILS=frozenset({"someone@else.com"}))
    def test_invite_only_cannot_be_bypassed_via_basic_auth(self):
        r = APIClient().get("/api/profile/", **self._basic("cand_a"))
        self.assertIn(r.status_code, UNAUTH, "HTTP Basic auth skips the PILOT_INVITE_ONLY gate")

    def test_login_endpoint_is_throttled(self):
        c = APIClient()
        codes = [c.post("/api/login/", {"username": "cand_a", "password": "wrong"}, format="json").status_code for _ in range(8)]
        self.assertIn(429, codes)

    def test_basic_auth_cannot_be_used_to_guess_passwords(self):
        # Even the *correct* password must not authenticate over HTTP Basic,
        # otherwise Basic is an unthrottled password-guessing oracle.
        r = APIClient().get("/api/profile/", **self._basic("cand_a", PASSWORD))
        self.assertIn(r.status_code, UNAUTH, "HTTP Basic auth accepted (unthrottled password oracle)")

    def test_unauthenticated_api_returns_401_for_frontend_logout_hook(self):
        self.assertEqual(APIClient().get("/api/profile/").status_code, 401)

    def test_logout_requires_post(self):
        c = self.as_(self.cand_a)
        r = c.get("/api/logout/")
        self.assertEqual(r.status_code, 405, "GET /api/logout/ logs the user out (CSRF-able via <img src>)")


# =========================================================================
# 7. Upload abuse -> stored XSS against recruiters
# =========================================================================
class UploadAbuseTests(AccessControlBase):
    def test_profile_resume_rejects_html(self):
        evil = SimpleUploadedFile("cv.html", b"<script>alert(document.cookie)</script>", content_type="text/html")
        r = self.as_(self.cand_a).patch("/api/profile/resume/", {"resume": evil}, format="multipart")
        self.assertEqual(r.status_code, 400, "Profile resume accepts arbitrary file types (e.g. .html)")

    def test_resume_endpoint_never_serves_active_content_inline(self):
        evil = SimpleUploadedFile("cv.html", b"<script>alert(1)</script>", content_type="text/html")
        app = self._app(self.cand_b, self.job_a, resume=evil)
        r = self.as_(self.rec_a).get(f"/api/applications/{app.id}/resume/")
        ctype = r.get("Content-Type", "")
        disp = r.get("Content-Disposition", "")
        safe = not ctype.startswith(("text/html", "image/svg", "application/xhtml")) or disp.startswith("attachment")
        self.assertTrue(safe, f"Resume served inline as {ctype!r} -> stored XSS in recruiter's session")

    def test_application_resume_checks_magic_bytes(self):
        payload = self._app_payload(self.job_b)
        payload["resume_snapshot"] = SimpleUploadedFile("cv.pdf", b"<html>not a pdf</html>", content_type="application/pdf")
        r = self.as_(self.cand_a).post("/api/applications/", payload)
        self.assertEqual(r.status_code, 400, "Application resume only checks extension, not file signature")


# =========================================================================
# 8. Input validation on agent settings
# =========================================================================
class AgentInputValidationTests(AccessControlBase):
    def test_non_numeric_threshold_is_400_not_500(self):
        c = self.as_(self.cand_a)
        c.raise_request_exception = False
        r = c.put("/api/agents/auto-apply/settings/", {"min_score_threshold": "abc"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_daily_cap_is_bounded(self):
        c = self.as_(self.cand_a)
        c.put("/api/agents/auto-apply/settings/", {"daily_cap": 10**6}, format="json")
        from agents.models import AutoApplySettings
        self.assertLessEqual(AutoApplySettings.objects.get(user=self.cand_a).daily_cap, 25)


# =========================================================================
# 9. Rate limiting on expensive endpoints
# =========================================================================
class RateLimitTests(AccessControlBase):
    def test_agent_run_now_is_throttled(self):
        c = self.as_(self.cand_a)
        codes = [c.post("/api/agents/auto-apply/run-now/").status_code for _ in range(12)]
        self.assertIn(429, codes)

    def test_booking_link_is_throttled_per_ip(self):
        c = self.as_(None)
        codes = [c.get(f"/api/agents/schedule/guess-{i}/").status_code for i in range(35)]
        self.assertIn(429, codes)

    def test_profile_text_update_not_counted_as_upload(self):
        c = self.as_(self.cand_a)
        codes = [c.patch("/api/profile/resume/", {"bio": f"b{i}"}, format="json").status_code for i in range(25)]
        self.assertNotIn(429, codes)


# =========================================================================
# 10. Deployment-config hardening (merged from the old tests_security_regression.py)
# =========================================================================
class ConfigHardeningTests(TestCase):
    def test_minio_bucket_is_private(self):
        from pathlib import Path
        compose = (Path(__file__).resolve().parents[3] / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("mc anonymous set none", compose)
        self.assertNotIn("mc anonymous set download", compose)

    def test_real_settings_refuse_insecure_secret_key_in_production(self):
        """Import the actual settings module in a clean process with DEBUG=False."""
        import os
        import subprocess
        import sys
        from pathlib import Path
        env = {**os.environ, "DEBUG": "False", "SECRET_KEY": "django-insecure-short",
               "ALLOWED_HOSTS": "example.com", "DJANGO_SETTINGS_MODULE": "job.settings"}
        proc = subprocess.run(
            [sys.executable, "-c", "import django; django.setup()"],
            cwd=Path(__file__).resolve().parents[2], env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("ImproperlyConfigured", proc.stderr)


class OptionalReferralSourceTests(AccessControlBase):
    """Referral source is optional; the application still counts as an applicant for the job's recruiter."""

    def test_apply_without_referral_source_is_counted(self):
        job = self._job(self.rec_b, "Fresh job for referral test")
        payload = self._app_payload(job)
        payload.pop("referral_source")
        payload["resume_snapshot"] = _pdf()
        r = self.as_(self.cand_b).post("/api/applications/", payload)
        self.assertEqual(r.status_code, 201, r.content)
        jobs = self.as_(self.rec_b).get("/api/jobs/?manage=true").json()
        jobs = jobs.get("results", jobs) if isinstance(jobs, dict) else jobs
        counts = {j["id"]: j["applications_count"] for j in jobs}
        self.assertEqual(counts[job.id], 1)


class ProfileResumeFallbackTests(AccessControlBase):
    """Applying without a new file uses the profile resume (the form shows it as attached)."""

    def test_apply_without_file_uses_profile_resume(self):
        cand = self._user("cand_profile_cv", candidate=True)
        cand.candidate_profile.resume.save("profile_cv.pdf", _pdf(), save=True)
        job = self._job(self.rec_b, "Fallback job")
        r = self.as_(cand).post("/api/applications/", self._app_payload(job))
        self.assertEqual(r.status_code, 201, r.content)
        from application.models import Application
        app = Application.objects.get(candidate=cand, job=job)
        self.assertTrue(app.resume_snapshot)
        self.assertEqual(app.resume_snapshot.name, cand.candidate_profile.resume.name)

    def test_apply_without_any_resume_explains_why(self):
        cand = self._user("cand_no_cv", candidate=True)
        job = self._job(self.rec_b, "No resume job")
        r = self.as_(cand).post("/api/applications/", self._app_payload(job))
        self.assertEqual(r.status_code, 400)
        self.assertIn("default resume to your profile", str(r.json()["resume_snapshot"]))


class ApplicantMatchScoreTests(AccessControlBase):
    """Recruiters can sort applicants by match score; scores never leak across recruiters."""

    def test_owner_gets_a_score_per_applicant(self):
        from unittest import mock
        fake = mock.Mock(match_score=83, recommendation="Strong match")
        with mock.patch("application.ai.pipeline.MatchingPipeline.analyze_resume", return_value=fake) as analyze:
            r = self.as_(self.rec_a).get(f"/api/applications/match-scores/?job={self.job_a.id}")
            again = self.as_(self.rec_a).get(f"/api/applications/match-scores/?job={self.job_a.id}")
        self.assertEqual(r.status_code, 200)
        scores = {s["id"]: s["match_score"] for s in r.json()["scores"]}
        self.assertEqual(scores.get(self.app_a.id), 83)
        self.assertEqual(again.json(), r.json())
        self.assertEqual(analyze.call_count, len(scores))  # second call served from cache

    def test_other_recruiter_and_candidates_get_nothing(self):
        r = self.as_(self.rec_b).get(f"/api/applications/match-scores/?job={self.job_a.id}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["scores"], [])
        self.assertEqual(self.as_(self.cand_a).get(f"/api/applications/match-scores/?job={self.job_a.id}").status_code, 403)
        self.assertEqual(self.as_(self.rec_a).get("/api/applications/match-scores/?job=abc").status_code, 400)
