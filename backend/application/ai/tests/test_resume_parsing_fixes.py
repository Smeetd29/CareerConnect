"""Regression tests for resume parsing bugs found in the deploy-readiness pass."""
from django.test import SimpleTestCase

from application.ai.autofill import (
    _experience_from_header_lines,
    _institution_from_degree_line,
    validate_degree,
)
from application.ai.intelligence import _deterministic_resume_facts
from application.ai.parsing import _split_two_columns
from application.ai.pipeline import AIServiceError, _decode_resume

TWO_COLUMN_LAYOUT = """                     Rahul Verma
rahul@example.com | +91 99887 76655

SKILLS                                  SUMMARY
Python, Pandas, SQL                     Data scientist with 4 years.
EDUCATION                               EXPERIENCE
M.Sc. in Statistics, Pune               Data Scientist | Insightloop | 2021 - Present
                                        - Built forecasting models.
"""

ONE_COLUMN_RIGHT_DATES = """Arjun Mehta
EXPERIENCE
Senior Engineer, Finlytics                         2020 - Present
Software Engineer, Codewave                        2016 - 2020
SKILLS
Python, Django
"""


class TwoColumnPdfTests(SimpleTestCase):
    def test_columns_are_read_one_after_the_other(self):
        out = _split_two_columns(TWO_COLUMN_LAYOUT)
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        self.assertEqual(lines[0], "Rahul Verma")  # header stays first
        self.assertLess(lines.index("SKILLS"), lines.index("Python, Pandas, SQL"))
        self.assertLess(lines.index("Python, Pandas, SQL"), lines.index("EDUCATION"))
        self.assertLess(lines.index("EDUCATION"), lines.index("SUMMARY"))
        self.assertIn("Data Scientist | Insightloop | 2021 - Present", lines)

    def test_one_column_with_right_aligned_dates_is_unchanged(self):
        self.assertEqual(_split_two_columns(ONE_COLUMN_RIGHT_DATES), ONE_COLUMN_RIGHT_DATES)


class DamagedFileTests(SimpleTestCase):
    def test_damaged_pdf_raises_clear_error_instead_of_reading_bytes_as_text(self):
        with self.assertRaisesMessage(AIServiceError, "damaged"):
            _decode_resume(b"%PDF-1.4\n1 0 obj << /Type /Catalog >> trunc", "resume.pdf")

    def test_plain_text_still_decodes(self):
        self.assertEqual(_decode_resume(b"Jane Doe\nPython", "resume.txt"), "Jane Doe\nPython")


class ExperienceHeaderTests(SimpleTestCase):
    def test_common_header_formats(self):
        section = "\n".join([
            "Regional Sales Manager | Cloudnine Software | 2019 - Present",
            "- Managed a team of 12.",
            "Audit Associate at Kapoor Audit LLP (2017 - 2020)",
            "Growthmint Media - Digital Marketing Executive, Jan 2023 - Present",
        ])
        got = [(e.role, e.company) for e in _experience_from_header_lines(section)]
        self.assertEqual(got, [
            ("Regional Sales Manager", "Cloudnine Software"),
            ("Audit Associate", "Kapoor Audit LLP"),
            ("Digital Marketing Executive", "Growthmint Media"),
        ])

    def test_bullet_is_never_the_company(self):
        section = "Software Engineer | Codewave Systems | 2016 - 2020\n- Built Django services."
        entry = _experience_from_header_lines(section)[0]
        self.assertEqual(entry.company, "Codewave Systems")
        self.assertIn("Built Django services", entry.evidence)


class EducationTests(SimpleTestCase):
    def test_indian_degree_abbreviations(self):
        for degree, level in [("M.Sc. in Statistics", "Master"), ("B.Com in Accounting", "Bachelor"),
                              ("BBA in Marketing", "Bachelor"), ("B.Sc. in CS", "Bachelor"), ("M.Com", "Master")]:
            self.assertEqual(validate_degree(degree)[2], level, degree)

    def test_institution_without_university_keyword(self):
        self.assertEqual(_institution_from_degree_line("B.Tech in Computer Science, NIT Trichy, 2016"), "NIT Trichy")
        self.assertIsNone(_institution_from_degree_line("Coursework: algorithms, 2016"))


class ResumeCheckSkillsTests(SimpleTestCase):
    def test_companies_schools_and_dates_are_not_listed_as_skills(self):
        text = "\n".join([
            "Arjun Mehta", "SKILLS", "Python, Django, PostgreSQL", "EXPERIENCE",
            "Senior Backend Engineer | Finlytics Pvt Ltd | 2020 - Present", "- Led the payments API team.",
            "EDUCATION", "B.Tech in Computer Science, NIT Trichy, 2016",
        ])
        skills = [s["skill"] for s in _deterministic_resume_facts(text)["skills"]]
        for junk in ("Finlytics Pvt Ltd", "NIT Trichy", "- Present", "Present"):
            self.assertNotIn(junk, skills)
        for real in ("Python", "Django", "PostgreSQL"):
            self.assertIn(real, skills)
