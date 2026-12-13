"""Tune level-fit penalties on the DEV split only (train + validation; never test).

Usage (from backend/): python -m eval.scripts.tune_level_fit
Scores every dev candidate once, records raw scores and seniority labels, then
re-ranks offline for each (up, down, free) setting and reports dev nDCG@5, the
validation-only nDCG@5, and the share of top-5 slots 2+ levels away from the candidate.
"""
from __future__ import annotations

import csv
import itertools
import statistics
import sys
from pathlib import Path

backend = Path(__file__).resolve().parents[2]
for p in (backend.parent, backend, backend / "eval"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from application.ai import ranking  # noqa: E402
from application.ai.extraction import SENIORITY_ORDINAL  # noqa: E402
from eval.src.data_loader import GoldenDataLoader  # noqa: E402
from eval.src.recommendation_evaluator import calculate_ndcg_at_k  # noqa: E402
from eval.src.recommendation_evaluator import RecommendationEvaluator  # noqa: E402


def main():
    eval_root = backend / "eval"
    splits = {r["candidate_id"]: r["split"] for r in csv.DictReader(open(eval_root / "datasets/golden_candidate_splits.csv"))}
    dev = sorted(c for c, s in splits.items() if s in ("train", "validation"))
    ev = RecommendationEvaluator(loader=GoldenDataLoader(dataset_dir=eval_root / "datasets"))

    rows: dict[str, list] = {}
    current: list = []
    original = ranking.level_fit_adjust

    covs: list = []
    orig_cov = ranking.profile_coverage

    def record(score, cand, job, **kw):
        current.append((score, cand, job, covs[-1] if covs else 0.0))
        return score

    def record_cov(*a, **kw):
        v = orig_cov(*a, **kw)
        covs.append(v)
        return v

    ranking.level_fit_adjust = record
    ranking.profile_coverage = record_cov
    try:
        for cid in dev:
            current.clear()
            r = ev.evaluate_candidate(cid)
            # evaluate_candidate scores prepared jobs in order; pair records with job ids
            ids = list(r.stages.raw_retrieved_ids)
            rows[cid] = (list(zip(ids, current)), r.graded_relevance)
    finally:
        ranking.level_fit_adjust = original
        ranking.profile_coverage = orig_cov

    def run(up, down, free, alpha=0.0):
        nd, far, slots = [], 0, 0
        val = []
        for cid, (items, grades) in rows.items():
            scored = []
            for jid, (raw, cl, jl, cov) in items:
                adj = original(raw, cl, jl, up=up, down=down, free=free) + alpha * (cov - 0.5)
                scored.append((max(0, min(100, int(round(adj)))), jid, cl, jl))
            scored.sort(key=lambda x: x[0], reverse=True)
            top = [jid for _, jid, _, _ in scored[:5]]
            v = calculate_ndcg_at_k(top, grades, 5)
            nd.append(v)
            if splits[cid] == "validation":
                val.append(v)
            for _, _, cl, jl in scored[:5]:
                c, j = SENIORITY_ORDINAL.get((cl or "").lower(), 0), SENIORITY_ORDINAL.get((jl or "").lower(), 0)
                if c and j:
                    slots += 1
                    far += abs(c - j) >= 2
        return statistics.mean(nd), statistics.mean(val), far / max(1, slots)

    base = run(0, 0, 0)
    print(f"baseline dev nDCG@5={base[0]:.4f} val={base[1]:.4f} top5 slots 2+ levels away={base[2]:.1%}")
    results = []
    for up, down, free in itertools.product([0, 3, 6, 9, 12, 16], [0, 3, 6, 9, 12, 16], [0, 1]):
        results.append(((up, down, free), run(up, down, free)))
    results.sort(key=lambda x: -x[1][0])
    for (up, down, free), (d, v, far) in results[:6]:
        print(f"up={up:2d} down={down:2d} free={free} dev={d:.4f} val={v:.4f} far={far:.1%}")
    print("coverage blend (alpha points per unit coverage), with up=3 down=6 free=1:")
    for alpha in [0, 5, 10, 15, 20, 30]:
        d, v, far = run(3, 6, 1, alpha)
        print(f"  alpha={alpha:2d} dev={d:.4f} val={v:.4f} far={far:.1%}")


if __name__ == "__main__":
    main()
