"""Checks production recommendations (JobRecommendationService) for each corpus resume.

Run inside Django against a database with jobs, e.g.:
  python manage.py shell -c "import runpy; runpy.run_module('eval.scripts.check_live_recommendations', run_name='__main__')" <corpus_dir> <username>
(or set CHECK_CORPUS / CHECK_USER env vars).

For each resume: top-10 recommendations, and checks that
- every matched skill appears in the resume text and in the job's text (match reasons are true),
- no posting appears twice, no expired or inactive job appears, no skill chip repeats.
Prints the top 5 per resume so obviously wrong jobs can be spotted.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from django.core.files.base import ContentFile
from django.utils import timezone

from application.ai.extraction import SkillNormalizer
from application.ai.pipeline import extract_raw_text
from application.ai.recommendations import JobRecommendationService
from jobs.models import Job
from users.models import CandidateProfile, User

_norm = SkillNormalizer()


def _present(skill: str, text: str) -> bool:
    low = text.lower()
    cands = {skill.lower(), _norm.normalize(skill).lower()}
    cands |= {alias for alias, canon in _norm._aliases.items() if canon.lower() in cands}
    return any(re.search(r"(?<![\w.])" + re.escape(c) + r"(?![\w])", low) for c in cands if c)


def main(corpus: Path, username: str) -> int:
    user = User.objects.get(username=username)
    profile, _ = CandidateProfile.objects.get_or_create(user=user)
    svc = JobRecommendationService()
    problems = 0
    for path in sorted(corpus.glob("r*.*")):
        profile.resume.save(path.name, ContentFile(path.read_bytes()), save=True)
        text = extract_raw_text(profile.resume)
        user = User.objects.get(pk=user.pk)  # fresh instance: Django caches candidate_profile per instance
        resp = svc.get_recommendations(user, min_match=50, force_refresh=True)  # what users see by default
        recs = resp.results[:10]
        print(f"\n{path.name}: {resp.matched_count} recs; top 5:")
        seen = set()
        for rank, r in enumerate(recs, 1):
            job = Job.objects.get(pk=r.job_id)
            issues = []
            key = (job.recruiter_id, job.title.strip().lower(), " ".join(job.description.split()).lower())
            if key in seen:
                issues.append("DUPLICATE_POSTING")
            seen.add(key)
            if not job.is_active or (job.expires_at and job.expires_at <= timezone.now()):
                issues.append("EXPIRED_OR_INACTIVE")
            if len({m.lower() for m in r.matched_skills}) != len(r.matched_skills):
                issues.append("REPEATED_CHIP")
            for m in r.matched_skills:
                if not _present(m, text):
                    issues.append(f"REASON_NOT_IN_RESUME:{m}")
                if not _present(m, f"{job.title} {job.description}"):
                    issues.append(f"REASON_NOT_IN_JOB:{m}")
            problems += len(issues)
            if rank <= 5 or issues:
                print(f"  {rank:2d}. {r.match_score:3d}% {job.title[:48]:48s} matched={r.matched_skills[:5]} {' '.join(issues)}")
    print(f"\nTOTAL ISSUES: {problems}")
    return problems


if __name__ == "__main__":
    corpus = Path(os.environ.get("CHECK_CORPUS") or sys.argv[1])
    main(corpus, os.environ.get("CHECK_USER") or (sys.argv[2] if len(sys.argv) > 2 else "qa_candidate"))
