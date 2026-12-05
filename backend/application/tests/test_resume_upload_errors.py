"""Bad resume files get a clear error and never a 500 (deploy-readiness pass)."""
import io
import tempfile

import docx
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from application.validators import UNREADABLE_RESUME_MESSAGE
from users.models import CandidateProfile, User

_MEDIA = tempfile.mkdtemp(prefix="cc-test-media-")


def _docx(text: str) -> bytes:
    document = docx.Document()
    for line in text.splitlines():
        document.add_paragraph(line)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


READABLE = _docx(
    "Priya Nair\npriya@example.com\nSKILLS\nPython, Django, SQL, Git\nEXPERIENCE\n"
    "Software Developer | Brightlabs | 2022 - Present\n- Built REST APIs in Django for a payments product.\n"
    "EDUCATION\nB.E. in Computer Science, Anna University, 2022"
)


@override_settings(MEDIA_ROOT=_MEDIA)
class ResumeUploadErrorTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user("cand_upload", password="Str0ng-Passw0rd!x", is_candidate=True)
        CandidateProfile.objects.create(user=self.user)
        self.client.force_authenticate(self.user)

    def _upload(self, name, data, content_type="application/pdf"):
        return self.client.post(
            "/api/profile/resume/", {"resume": SimpleUploadedFile(name, data, content_type=content_type)}, format="multipart"
        )

    def test_image_only_pdf_is_rejected_with_clear_message(self):
        # A valid PDF with no text layer (like a phone scan).
        import pypdf

        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=612, height=792)
        buf = io.BytesIO()
        writer.write(buf)
        pdf = buf.getvalue()
        response = self._upload("scan.pdf", pdf)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["resume"][0], UNREADABLE_RESUME_MESSAGE)

    def test_damaged_pdf_is_rejected_with_clear_message(self):
        response = self._upload("broken.pdf", b"%PDF-1.4\n1 0 obj << /Type /Catalog >> truncated")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("damaged", str(response.data["resume"][0]))

    def test_readable_docx_is_saved(self):
        response = self._upload("cv.docx", READABLE,
                                "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_unreadable_saved_resume_gives_message_not_500(self):
        profile = self.user.candidate_profile
        profile.resume.save("old_scan.pdf", SimpleUploadedFile("old_scan.pdf", b"%PDF-1.4 broken"), save=True)
        from jobs.models import Job

        recruiter = User.objects.create_user("rec_upload", password="Str0ng-Passw0rd!x", is_recruiter=True)
        Job.objects.create(recruiter=recruiter, title="Python Developer", description="Python and Django.",
                           category="Engineering", pay_amount=1000)
        response = self.client.get("/api/ai/recommendations/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["message"], UNREADABLE_RESUME_MESSAGE)
        self.assertEqual(response.data["results"], [])


class SeedCommandProductionGuardTests(APITestCase):
    """The demo seed creates a login with a known password; it must not run in production."""

    def test_refuses_without_debug(self):
        from django.core.management import CommandError, call_command
        from django.test import override_settings

        with override_settings(DEBUG=False):
            with self.assertRaises(CommandError):
                call_command("seed_recommendation_jobs")
        self.assertFalse(User.objects.filter(username="Jeet").exists())
