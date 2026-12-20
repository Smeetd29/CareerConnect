"""Candidate emails: application received, shortlisted, rejected, accepted.

All mail goes to Django's in-memory outbox (the test runner's locmem backend): nothing is sent.
"""
import shutil
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from application.models import Application
from jobs.models import Job
from users.models import CandidateProfile, RecruiterProfile

User = get_user_model()
_TMP_MEDIA = tempfile.mkdtemp(prefix="cc_mail_media_")
SENDER = "CareerConnect <sender@example.com>"


def _pdf(name="cv.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4\n% test resume\n", content_type="application/pdf")


@override_settings(
    MEDIA_ROOT=_TMP_MEDIA, USE_S3_STORAGE=False, PILOT_INVITE_ONLY=False,
    DEFAULT_FROM_EMAIL=SENDER, PUBLIC_APP_URL="https://careers.example.com",
    SCREENING_AGENT_ENABLED=False, SCHEDULING_AGENT_ENABLED=False,  # only the emails under test
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ApplicationEmailTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_TMP_MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        from application.ai import tasks as ai_tasks
        p = mock.patch.object(ai_tasks.rebuild_faiss_index_task, "delay", return_value=None)
        p.start()
        self.addCleanup(p.stop)
        self.client = APIClient()
        self.rec = User.objects.create_user("mail_rec", email="rec@example.com", password="x", is_recruiter=True)
        RecruiterProfile.objects.update_or_create(user=self.rec, defaults={"company_name": "Acme Labs"})
        self.cand = User.objects.create_user("mail_cand", email="cand@example.com", password="x", is_candidate=True)
        CandidateProfile.objects.get_or_create(user=self.cand)
        self.job = Job.objects.create(recruiter=self.rec, title="Data Engineer", pay_amount=1000,
                                      category="Engineering", description="Python.")
        mail.outbox = []

    def _payload(self):
        return {"job": self.job.id, "full_name": "Asha Rao", "email": "asha@example.com", "phone_number": "1",
                "university_name": "U", "university_country": "X", "academic_level": "UG", "stream": "CS",
                "current_year": "4", "graduation_year": 2026, "major": "CS", "grading_system": "GPA",
                "overall_grade": "4", "skills": "py", "area_of_interest": "ml",
                "linkedin_profile": "https://linkedin.com/in/x", "work_authorization_country": "X",
                "resume_snapshot": _pdf()}

    def _apply(self):
        self.client.force_authenticate(self.cand)
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post("/api/applications/", self._payload(), format="multipart")
        self.assertEqual(r.status_code, 201, r.content)
        return Application.objects.get(pk=r.json()["id"])

    def _set_status(self, app, status):
        self.client.force_authenticate(self.rec)
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.patch(f"/api/applications/{app.id}/", {"status": status}, format="json")
        self.assertEqual(r.status_code, 200, r.content)

    def test_apply_sends_received_email_from_configured_sender(self):
        app = self._apply()
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.from_email, SENDER)
        self.assertEqual(m.to, ["asha@example.com"])  # the address on the application form
        self.assertEqual(m.subject, "Application received: Data Engineer at Acme Labs")
        self.assertIn("Hi Asha Rao", m.body)
        self.assertIn("https://careers.example.com/applied-jobs", m.body)
        self.assertEqual(app.status, "PENDING")

    def test_status_emails(self):
        app = self._apply()
        expected = {
            "SHORTLISTED": "You've been shortlisted: Data Engineer at Acme Labs",
            "ACCEPTED": "Congratulations! Your application for Data Engineer was accepted",
            "REJECTED": "Update on your application for Data Engineer at Acme Labs",
        }
        for status, subject in expected.items():
            mail.outbox = []
            self._set_status(app, status)
            self.assertEqual([m.subject for m in mail.outbox], [subject], status)
            self.assertEqual(mail.outbox[0].from_email, SENDER)
            self.assertEqual(mail.outbox[0].to, ["asha@example.com"])

    def test_no_email_for_reviewing_or_unchanged_status(self):
        app = self._apply()
        mail.outbox = []
        self._set_status(app, "REVIEWING")
        self.assertEqual(mail.outbox, [])
        self._set_status(app, "SHORTLISTED")
        self._set_status(app, "SHORTLISTED")  # same status again: no second email
        self.assertEqual(len(mail.outbox), 1)

    def test_submitting_auto_apply_draft_sends_received(self):
        app = Application.objects.create(
            job=self.job, candidate=self.cand, full_name="Asha Rao", email="asha@example.com", phone_number="1",
            university_name="U", university_country="X", academic_level="UG", stream="CS", current_year="4",
            graduation_year=2026, major="CS", grading_system="GPA", overall_grade="4", skills="py",
            area_of_interest="ml", linkedin_profile="https://linkedin.com/in/x", work_authorization_country="X",
            resume_snapshot="resumes/x.pdf", status="DRAFT")
        self.assertEqual(mail.outbox, [])  # a draft is not an application yet
        with self.captureOnCommitCallbacks(execute=True):
            app.status = "PENDING"
            app.save()
        self.assertEqual([m.subject for m in mail.outbox], ["Application received: Data Engineer at Acme Labs"])

    def test_mail_server_failure_does_not_break_apply_or_status_change(self):
        with mock.patch("application.emails.send_mail", side_effect=OSError("smtp down")), \
                self.assertLogs("application.emails", level="WARNING") as logs:
            app = self._apply()
            self._set_status(app, "ACCEPTED")
        self.assertEqual(Application.objects.get(pk=app.pk).status, "ACCEPTED")
        self.assertTrue(any("smtp down" in line for line in logs.output))

    def test_agent_emails_use_the_same_sender(self):
        from agents.tools import send_email
        send_email("interview_invitation", "asha@example.com", {"subject": "s", "body": "b"})
        self.assertEqual(mail.outbox[0].from_email, SENDER)
