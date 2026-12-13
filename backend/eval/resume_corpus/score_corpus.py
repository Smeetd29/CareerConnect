"""Scores resume parsing (autofill profile) and the resume check against ground truth.

Usage (from backend/): python -m eval.resume_corpus.score_corpus <corpus_dir> [--verbose]
Build the corpus first with: python -m eval.resume_corpus.build_corpus <corpus_dir>

Field accuracy counts every field present in a readable resume: name, email, phone,
each skill, each job's title and company, each degree's type, institution and year.
The resume check is scored for invented content: every listed skill, strength and
detail must appear in the resume text, and listed "skills" must not be company,
school or date fragments.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

backend = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(backend))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "job.settings")
import django  # noqa: E402

django.setup()

from django.core.files.base import File  # noqa: E402

from application.ai.autofill import ResumeAutofillService  # noqa: E402
from application.ai.intelligence import build_resume_insights  # noqa: E402
from application.ai.pipeline import extract_raw_text  # noqa: E402


def norm(s) -> str:
    return re.sub(r"[^a-z0-9+#]", "", str(s or "").lower())


def contains(hay, needle) -> bool:
    return bool(norm(needle)) and norm(needle) in norm(hay)


def score_one(path: Path, truth: dict, verbose: bool):
    with open(path, "rb") as fh:
        result = ResumeAutofillService().process(file_source=File(fh, name=path.name)).model_dump()
    data = result["autofill_data"]
    c, edu = data["contact"], data["education"]
    got_skills = [norm(s) for s in (data["skills"]["value"] or [])]
    exps = data.get("professional_experience") or []
    checks = []  # (field, ok, got)
    checks.append(("name", norm(c["full_name"]["value"]) == norm(truth["name"]), c["full_name"]["value"]))
    checks.append(("email", (c["email"]["value"] or "").lower() == truth["email"].lower(), c["email"]["value"]))
    checks.append(("phone", re.sub(r"\D", "", c["phone"]["value"] or "")[-10:] == re.sub(r"\D", "", truth["phone"])[-10:], c["phone"]["value"]))
    for sk in truth["skills"]:
        checks.append((f"skill:{sk}", norm(sk) in got_skills, None))
    for title, company, _dates, _b in truth["experience"]:
        match = next((e for e in exps if contains(e.get("role"), title) or contains(title, e.get("role") or "~")), None)
        checks.append((f"exp_title:{title}", match is not None, [e.get("role") for e in exps]))
        checks.append((f"exp_company:{company}", match is not None and contains(match.get("company"), company), match and match.get("company")))
    for deg, field, inst, yr in truth["education"][:1]:  # the form holds one education entry
        checks.append(("edu_degree", contains(edu["degree"]["value"], deg), edu["degree"]["value"]))
        checks.append(("edu_institution", contains(edu["institution"]["value"], inst) or contains(inst, edu["institution"]["value"] or "~"), edu["institution"]["value"]))
        checks.append(("edu_year", str(edu["graduation_year"]["value"] or "") == yr, edu["graduation_year"]["value"]))

    # Resume check (deterministic path; no LLM key in tests).
    with open(path, "rb") as fh:
        text = extract_raw_text(File(fh, name=path.name))
    ins = build_resume_insights(text)
    listed = [item["skill"] for item in ins.get("verified_skills") or []]
    blob = json.dumps(ins, ensure_ascii=False)
    invented, junk = [], []
    for item in listed:
        if not contains(text, item):
            invented.append(item)
    for group in ("experience", "education", "projects", "certifications"):
        for fact in (ins.get("verified_facts") or {}).get(group) or []:
            if not contains(text, fact.get("evidence")):
                invented.append(fact.get("evidence"))
    other_skills = []
    non_skills = {norm(x) for x in [truth["name"]] + [e[1] for e in truth["experience"]] + [e[2] for e in truth["education"]]}
    for item in list(listed) + list(other_skills or []):
        n = norm(item)
        if n in non_skills or n in {"present", ""} or re.fullmatch(r"\d{4}", n or ""):
            junk.append(item)
    ok = sum(1 for _, good, _ in checks if good)
    if verbose:
        for f, good, got in checks:
            if not good:
                print(f"   MISS {path.name} {f} got={got}")
        if invented or junk:
            print(f"   CHECK {path.name} invented={invented} junk={junk}")
    return ok, len(checks), invented, junk, blob


def bad_file(path: Path):
    """A bad file must raise a clean, explainable error or produce an empty profile; never crash."""
    from application.validators import validate_resume_upload
    from rest_framework.exceptions import ValidationError

    with open(path, "rb") as fh:
        f = File(fh, name=path.name)
        f.size = path.stat().st_size
        try:
            validate_resume_upload(f)
        except ValidationError as exc:
            return "rejected_at_upload", str(exc.detail[0] if isinstance(exc.detail, list) else exc.detail)[:120]
        try:
            text = extract_raw_text(f)
        except Exception as exc:  # what happens later in the flow
            return "unreadable_later", f"{type(exc).__name__}: {str(exc)[:100]}"
        return ("empty_text" if not (text or "").strip() else "accepted"), f"{len(text or '')} chars"


def main():
    corpus = Path(sys.argv[1])
    verbose = "--verbose" in sys.argv
    truth = json.loads((corpus / "ground_truth.json").read_text(encoding="utf-8"))
    tot_ok = tot = 0
    any_invented = any_junk = 0
    for name in sorted(truth):
        ok, n, inv, junk, _ = score_one(corpus / name, truth[name], verbose)
        tot_ok += ok
        tot += n
        any_invented += bool(inv)
        any_junk += bool(junk)
        print(f"{name:34s} fields {ok:2d}/{n:2d}  check: invented={len(inv)} junk={len(junk)}")
    print(f"FIELD ACCURACY {tot_ok}/{tot} = {tot_ok / tot:.1%}")
    print(f"RESUME CHECK: resumes with invented items {any_invented}/{len(truth)}, with non-skill items listed as skills {any_junk}/{len(truth)}")
    for p in sorted(corpus.glob("b*")):
        print(f"BAD {p.name:22s} -> {bad_file(p)}")


if __name__ == "__main__":
    main()
