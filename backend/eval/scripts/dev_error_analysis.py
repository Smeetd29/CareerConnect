"""Worst-ranked DEV candidates (train + validation splits only; never the test split).

Usage (from backend/): python -m eval.scripts.dev_error_analysis [n_worst] [--summary]
For each candidate: nDCG@5, the top 5 shown (title, rubric grade, job level), and the
best-graded jobs that did not make the top 5, so failures can be grouped by cause.
"""
from __future__ import annotations

import csv
import statistics
import sys
from pathlib import Path

backend = Path(__file__).resolve().parents[2]
for p in (backend.parent, backend, backend / "eval"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from eval.src.data_loader import GoldenDataLoader  # noqa: E402
from eval.src.recommendation_evaluator import RecommendationEvaluator  # noqa: E402

DEV_SPLITS = {"train", "validation"}


def dev_ids(eval_root: Path) -> dict[str, str]:
    rows = csv.DictReader(open(eval_root / "datasets/golden_candidate_splits.csv"))
    return {r["candidate_id"]: r["split"] for r in rows if r["split"] in DEV_SPLITS}


def main():
    n_worst = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 15
    eval_root = backend / "eval"
    splits = dev_ids(eval_root)
    ev = RecommendationEvaluator(loader=GoldenDataLoader(dataset_dir=eval_root / "datasets"))
    results = {cid: ev.evaluate_candidate(cid) for cid in sorted(splits)}
    by_split = {s: [r.ndcg_at_5 for c, r in results.items() if splits[c] == s] for s in DEV_SPLITS}
    allv = [r.ndcg_at_5 for r in results.values()]
    print(f"DEV n={len(allv)} nDCG@5={statistics.mean(allv):.4f} | "
          + " | ".join(f"{s} n={len(v)} {statistics.mean(v):.4f}" for s, v in sorted(by_split.items())))
    print(f"DEV P@5={statistics.mean(r.precision_at_5 for r in results.values()):.4f} "
          f"MRR={statistics.mean(r.mrr for r in results.values()):.4f}")
    if "--summary" in sys.argv:
        return
    for cid, r in sorted(results.items(), key=lambda kv: kv[1].ndcg_at_5)[:n_worst]:
        resume = ev.resumes[cid]
        grades = r.graded_relevance
        top = r.recommended_job_ids[:5] if hasattr(r, "recommended_job_ids") else r.stages.scored_ids[:5]
        prof = resume.candidate_profile
        print(f"\n{cid} nDCG@5={r.ndcg_at_5:.3f} roles={prof.get('preferred_roles')} level={prof.get('seniority')} "
              f"yrs={prof.get('experience_years')} skills={prof.get('skills', [])[:8]}")
        for jid in top:
            job = ev.jobs[jid]
            print(f"   shown  g={grades.get(jid, 0)} {job.title[:60]!r} [{job.seniority}]")
        best = sorted((j for j in grades if j not in top), key=lambda j: -grades[j])[:3]
        for jid in best:
            job = ev.jobs[jid]
            rank = r.stages.scored_ids.index(jid) + 1 if jid in r.stages.scored_ids else None
            print(f"   missed g={grades[jid]} rank={rank} {job.title[:60]!r} [{job.seniority}]")


if __name__ == "__main__":
    main()
