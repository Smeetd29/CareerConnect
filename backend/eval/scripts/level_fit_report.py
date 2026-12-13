"""Seniority fit of held-out top-5 recommendations.

Usage: python -m eval.scripts.level_fit_report [artifact.jsonl]
Counts how many top-5 slots for held-out (test) candidates at mid level or above
are two or more seniority levels below the candidate (for example, intern roles
for a mid-level engineer).
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parent.parent
LEVELS = {"intern": 0, "junior": 1, "mid": 2, "senior": 3, "lead": 4}


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else max((EVAL / "artifacts").glob("recommendation_results_*.jsonl"))
    split = {r["candidate_id"]: r["split"] for r in csv.DictReader(open(EVAL / "datasets/golden_candidate_splits.csv"))}
    resumes = {json.loads(l)["resume_id"]: json.loads(l) for l in open(EVAL / "datasets/golden_resumes.jsonl", encoding="utf-8")}
    jobs = {json.loads(l)["job_id"]: json.loads(l) for l in open(EVAL / "datasets/golden_jobs.jsonl", encoding="utf-8")}
    slots = below2 = below1 = 0
    for line in open(path, encoding="utf-8"):
        row = json.loads(line)
        if split.get(row["resume_id"]) != "test":
            continue
        cand = LEVELS.get(str(resumes[row["resume_id"]]["candidate_profile"].get("seniority", "")).lower())
        if cand is None or cand < 2:
            continue
        for job_id in row["recommended_job_ids"][:5]:
            gap = cand - LEVELS[jobs[job_id]["seniority"].lower()]
            slots += 1
            below2 += gap >= 2
            below1 += gap >= 1
    print(f"artifact: {path.name}")
    print(f"held-out mid+ top-5 slots={slots} >=2 levels below={below2} ({below2 / max(slots, 1):.1%}) "
          f">=1 below={below1} ({below1 / max(slots, 1):.1%})")


if __name__ == "__main__":
    main()
