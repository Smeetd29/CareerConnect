RESUME_TEXT = (
    "Alex Smith\nSummary: Senior Python dev with 6 years experience.\n"
    "Skills: Python, Django, PostgreSQL\nExperience: Built APIs.\nEducation: BS CS"
)
JOB_TITLE = "Python Dev"
JOB_DESCRIPTION = "Req: Python, Django"

SKILL_PROFILES = (
    ("backend development", "Python, Django, PostgreSQL, Celery, Redis"),
    ("web development", "TypeScript, React, CSS, accessibility, testing"),
    ("data engineering", "SQL, Airflow, Spark, data modeling, Python"),
    ("platform engineering", "Linux, Docker, Kubernetes, Terraform, AWS"),
    ("quality engineering", "Playwright, Python, pytest, CI, API testing"),
)


def embedding_comparison_texts():
    resumes, jobs = [RESUME_TEXT], [f"{JOB_TITLE}. {JOB_DESCRIPTION}"]
    assignments = ("payments", "logistics", "education", "healthcare", "publishing")
    for role, skills in SKILL_PROFILES:
        for assignment in assignments:
            if len(resumes) == 25:
                return resumes, jobs
            resumes.append(f"Summary: {role}.\nSkills: {skills}.\nExperience: Built software for {assignment}.")
            jobs.append(f"{role} engineer for {assignment}. Required skills: {skills}. Develop and maintain software.")
    return resumes, jobs
