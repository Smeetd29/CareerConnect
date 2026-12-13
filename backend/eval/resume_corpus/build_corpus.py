"""Builds the synthetic resume test corpus (all people and companies are fictional).

Usage (from backend/): python -m eval.resume_corpus.build_corpus [out_dir]
Writes N files plus ground_truth.json. Readable resumes cover PDF/DOCX, one and two
columns, fresher to senior, tech and non-tech. Bad files: empty, scanned (image-only),
corrupt, oversized (>10 MB), wrong content behind a .pdf name.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

PEOPLE = [
    dict(id="r01_senior_backend_pdf", fmt="pdf", layout="one", name="Arjun Mehta", email="arjun.mehta@examplemail.com", phone="+91 98765 43210",
         title="Senior Backend Engineer", summary="Backend engineer with 8 years building payment and data platforms.",
         skills=["Python", "Django", "PostgreSQL", "Redis", "Docker", "Kubernetes", "AWS", "REST APIs"],
         experience=[("Senior Backend Engineer", "Finlytics Pvt Ltd", "2020 - Present", "Led the payments API team; cut p95 latency 40%."),
                     ("Software Engineer", "Codewave Systems", "2016 - 2020", "Built Django services and PostgreSQL schemas.")],
         education=[("B.Tech", "Computer Science", "NIT Trichy", "2016")], level="senior", years=8),
    dict(id="r02_fresher_cs_docx", fmt="docx", layout="one", name="Priya Nair", email="priya.nair21@examplemail.com", phone="+91 91234 56789",
         title="Computer Science Graduate", summary="Recent CS graduate looking for a junior software developer role.",
         skills=["Java", "Python", "SQL", "Git", "HTML", "CSS"],
         experience=[("Software Development Intern", "Brightlabs", "May 2024 - Jul 2024", "Built a Spring Boot REST endpoint and unit tests.")],
         education=[("B.E.", "Computer Science", "Anna University", "2025")], level="junior", years=0),
    dict(id="r03_data_scientist_2col_pdf", fmt="pdf", layout="two", name="Rahul Verma", email="rahul.verma@examplemail.com", phone="+91 99887 76655",
         title="Data Scientist", summary="Data scientist with 4 years in forecasting and NLP.",
         skills=["Python", "Pandas", "Scikit-learn", "TensorFlow", "SQL", "Tableau", "Machine Learning"],
         experience=[("Data Scientist", "Insightloop Analytics", "2021 - Present", "Built demand forecasting models for retail clients."),
                     ("Data Analyst", "Numera Labs", "2020 - 2021", "Dashboards in Tableau and SQL reporting.")],
         education=[("M.Sc.", "Statistics", "University of Pune", "2020")], level="mid", years=4),
    dict(id="r04_sales_manager_docx", fmt="docx", layout="one", name="Sneha Kulkarni", email="sneha.k@examplemail.com", phone="+91 90000 11122",
         title="Regional Sales Manager", summary="Sales leader with 10 years in B2B SaaS and FMCG sales.",
         skills=["B2B Sales", "Negotiation", "CRM", "Salesforce", "Team Leadership", "Forecasting"],
         experience=[("Regional Sales Manager", "Cloudnine Software", "2019 - Present", "Managed a team of 12; grew revenue 35% year on year."),
                     ("Sales Executive", "FreshFoods India", "2014 - 2019", "Handled key retail accounts in Maharashtra.")],
         education=[("MBA", "Marketing", "Symbiosis Institute of Business Management", "2014")], level="senior", years=10),
    dict(id="r05_hr_generalist_pdf", fmt="pdf", layout="one", name="Fatima Sheikh", email="fatima.sheikh@examplemail.com", phone="+91 93333 44455",
         title="HR Generalist", summary="HR generalist with 3 years in recruitment and employee relations.",
         skills=["Recruitment", "Onboarding", "Employee Relations", "Payroll", "HRIS", "Communication"],
         experience=[("HR Generalist", "Peoplefirst Consulting", "2022 - Present", "Ran end-to-end hiring for 60+ roles a year.")],
         education=[("MBA", "Human Resources", "Christ University", "2021")], level="mid", years=3),
    dict(id="r06_frontend_table_docx", fmt="docx", layout="two", name="Karan Malhotra", email="karan.malhotra@examplemail.com", phone="+91 95555 66677",
         title="Frontend Developer", summary="Frontend developer with 5 years building React applications.",
         skills=["JavaScript", "TypeScript", "React", "Redux", "HTML", "CSS", "Jest"],
         experience=[("Frontend Developer", "Pixelcraft Studios", "2021 - Present", "Built a React design system used by 6 teams."),
                     ("Web Developer", "Sitesmith", "2019 - 2021", "Shipped responsive marketing sites.")],
         education=[("B.Tech", "Information Technology", "VIT Vellore", "2019")], level="mid", years=5),
    dict(id="r07_devops_lead_pdf", fmt="pdf", layout="one", name="Vikram Singh", email="vikram.singh@examplemail.com", phone="+91 97777 88899",
         title="DevOps Lead", summary="DevOps lead with 11 years in cloud infrastructure and CI/CD.",
         skills=["AWS", "Terraform", "Kubernetes", "Docker", "Jenkins", "Linux", "Python", "CI/CD"],
         experience=[("DevOps Lead", "Stackbridge Technologies", "2018 - Present", "Lead a team of 7 running 300 services on Kubernetes."),
                     ("Systems Engineer", "Netcore Infra", "2013 - 2018", "Linux administration and Jenkins pipelines.")],
         education=[("B.E.", "Electronics", "Pune University", "2013")], level="lead", years=11),
    dict(id="r08_marketing_2col_pdf", fmt="pdf", layout="two", name="Ananya Rao", email="ananya.rao@examplemail.com", phone="+91 96666 55544",
         title="Digital Marketing Executive", summary="Digital marketer with 2 years in SEO and paid campaigns.",
         skills=["SEO", "Google Ads", "Content Marketing", "Social Media Marketing", "Google Analytics"],
         experience=[("Digital Marketing Executive", "Growthmint Media", "2023 - Present", "Ran Google Ads campaigns with a 4x return on spend.")],
         education=[("BBA", "Marketing", "Mount Carmel College", "2022")], level="junior", years=2),
    dict(id="r09_student_intern_docx", fmt="docx", layout="one", name="Rohan Das", email="rohan.das@examplemail.com", phone="+91 94444 33322",
         title="Undergraduate Student", summary="Third-year B.Tech student seeking internship in web development.",
         skills=["Python", "Flask", "JavaScript", "MySQL", "Git"],
         experience=[],
         education=[("B.Tech", "Computer Science", "Jadavpur University", "2027")], level="intern", years=0),
    dict(id="r10_accountant_pdf", fmt="pdf", layout="one", name="Meera Iyer", email="meera.iyer@examplemail.com", phone="+91 92222 11100",
         title="Senior Accountant", summary="Chartered accountant with 7 years in audit and taxation.",
         skills=["Accounting", "Taxation", "Auditing", "Tally", "Excel", "GST", "Financial Reporting"],
         experience=[("Senior Accountant", "Sharma and Associates", "2020 - Present", "Managed GST filings and statutory audits for 40 clients."),
                     ("Audit Associate", "Kapoor Audit LLP", "2017 - 2020", "Statutory audits of manufacturing firms.")],
         education=[("B.Com", "Accounting", "University of Mumbai", "2016")], level="senior", years=7),
    dict(id="r11_android_docx", fmt="docx", layout="one", name="Aditya Joshi", email="aditya.joshi@examplemail.com", phone="+91 98888 77766",
         title="Android Developer", summary="Android developer with 3 years building consumer apps in Kotlin.",
         skills=["Kotlin", "Java", "Android", "Firebase", "REST APIs", "Git"],
         experience=[("Android Developer", "Appverse Labs", "2022 - Present", "Built a Kotlin app with 1M+ downloads.")],
         education=[("B.Tech", "Computer Engineering", "DY Patil College of Engineering", "2021")], level="mid", years=3),
    dict(id="r12_qa_engineer_pdf", fmt="pdf", layout="one", name="Neha Gupta", email="neha.gupta@examplemail.com", phone="+91 91111 22233",
         title="QA Automation Engineer", summary="QA engineer with 4 years in test automation.",
         skills=["Selenium", "Java", "TestNG", "API Testing", "Postman", "JIRA", "SQL"],
         experience=[("QA Automation Engineer", "Testpoint Solutions", "2021 - Present", "Built a Selenium framework covering 900 test cases."),
                     ("QA Analyst", "Bugfree Tech", "2020 - 2021", "Manual and API testing with Postman.")],
         education=[("B.Sc.", "Computer Science", "Delhi University", "2020")], level="mid", years=4),
]


def _sections(p):
    lines = [("h", "SUMMARY"), ("p", p["summary"]), ("h", "SKILLS"), ("p", ", ".join(p["skills"]))]
    if p["experience"]:
        lines.append(("h", "EXPERIENCE"))
        for t, c, d, b in p["experience"]:
            lines += [("b", f"{t} | {c} | {d}"), ("p", f"- {b}")]
    lines.append(("h", "EDUCATION"))
    for deg, field, inst, yr in p["education"]:
        lines.append(("p", f"{deg} in {field}, {inst}, {yr}"))
    return lines


def make_pdf(p) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, FrameBreak

    st = getSampleStyleSheet()
    buf = io.BytesIO()
    w, h = A4
    doc = BaseDocTemplate(buf, pagesize=A4)
    head = [Paragraph(p["name"], st["Title"]), Paragraph(p["title"], st["Heading3"]),
            Paragraph(f'{p["email"]} | {p["phone"]}', st["Normal"]), Spacer(1, 8)]
    body = []
    for kind, text in _sections(p):
        body.append(Paragraph(text, st["Heading2"] if kind == "h" else (st["Heading4"] if kind == "b" else st["Normal"])))
    if p["layout"] == "two":
        top = Frame(36, h - 150, w - 72, 110, id="top")
        left = Frame(36, 36, (w - 72) * 0.38, h - 196, id="left")
        right = Frame(36 + (w - 72) * 0.4, 36, (w - 72) * 0.6, h - 196, id="right")
        doc.addPageTemplates([PageTemplate(frames=[top, left, right])])
        # left column: skills + education; right: summary + experience
        secs = _sections(p)
        def block(names):
            out, on = [], False
            for kind, text in secs:
                if kind == "h":
                    on = text in names
                if on:
                    out.append(Paragraph(text, st["Heading2"] if kind == "h" else (st["Heading4"] if kind == "b" else st["Normal"])))
            return out
        story = head + [FrameBreak()] + block({"SKILLS", "EDUCATION"}) + [FrameBreak()] + block({"SUMMARY", "EXPERIENCE"})
    else:
        doc.addPageTemplates([PageTemplate(frames=[Frame(36, 36, w - 72, h - 72)])])
        story = head + body
    doc.build(story)
    return buf.getvalue()


def make_docx(p) -> bytes:
    import docx

    d = docx.Document()
    d.add_heading(p["name"], 0)
    d.add_paragraph(p["title"])
    d.add_paragraph(f'{p["email"]} | {p["phone"]}')
    secs = _sections(p)
    if p["layout"] == "two":
        table = d.add_table(rows=1, cols=2)
        left, right = table.rows[0].cells
        cur = None
        for kind, text in secs:
            if kind == "h":
                cur = left if text in ("SKILLS", "EDUCATION") else right
            cur.add_paragraph(text, style="Heading 2" if kind == "h" else None)
    else:
        for kind, text in secs:
            if kind == "h":
                d.add_heading(text.title(), 1)
            else:
                d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_scanned(p) -> bytes:
    """Image-only PDF: text rendered to pixels, no text layer (like a phone scan)."""
    from PIL import Image, ImageDraw
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    img = Image.new("RGB", (1240, 1754), "white")
    dr = ImageDraw.Draw(img)
    y = 60
    for line in [p["name"], p["email"], *[t for _, t in _sections(p)]]:
        dr.text((60, y), line, fill="black")
        y += 28
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawImage(ImageReader(img), 0, 0, *A4)
    c.save()
    return buf.getvalue()


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    truth = {}
    for p in PEOPLE:
        data = make_pdf(p) if p["fmt"] == "pdf" else make_docx(p)
        name = f'{p["id"]}.{p["fmt"]}'
        (out / name).write_bytes(data)
        truth[name] = {k: p[k] for k in ("name", "email", "phone", "skills", "experience", "education", "level", "years", "title")}
    bad = {
        "b01_empty.pdf": b"",
        "b02_scanned.pdf": make_scanned(PEOPLE[0]),
        "b03_corrupt.pdf": make_pdf(PEOPLE[2])[:700],
        "b04_oversized.pdf": make_pdf(PEOPLE[3]) + b"%" + b"0" * (11 * 1024 * 1024),
        "b05_not_a_pdf.pdf": b"<html><body>hello</body></html>",
    }
    for name, data in bad.items():
        (out / name).write_bytes(data)
    (out / "ground_truth.json").write_text(json.dumps(truth, indent=1), encoding="utf-8")
    print(f"wrote {len(PEOPLE)} readable + {len(bad)} bad files to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "files")
