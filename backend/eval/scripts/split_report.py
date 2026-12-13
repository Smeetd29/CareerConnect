"""Per-split summary of a recommendation results artifact.

Usage: python -m eval.scripts.split_report [artifact.jsonl]
Reports mean metrics per candidate split (train / validation / test) with a
95% bootstrap CI on test, so held-out numbers are never mixed with training ones.
"""
from __future__ import annotations

import csv
import json
import random
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parent.parent
METRICS = ("precision_at_5", "recall_at_5", "mrr", "ndcg_at_5", "ndcg_at_10", "latency_ms")


def load(path: Path):
    splits = {r["candidate_id"]: r["split"] for r in csv.DictReader(open(EVAL / "datasets/golden_candidate_splits.csv"))}
    rows = [json.loads(line) for line in open(path, encoding="utf-8")]
    return splits, rows


def ci(values, iters=2000, seed=7):
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(values) for _ in values) / len(values) for _ in range(iters))
    return means[int(0.025 * iters)], means[int(0.975 * iters)]


def stage_values(rows, stage, metric):
    out = []
    for r in rows:
        s = (r.get("stages") or {}).get(stage)
        if isinstance(s, dict) and metric in s:
            out.append(s[metric])
    return out


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else max((EVAL / "artifacts").glob("recommendation_results_*.jsonl"))
    splits, rows = load(path)
    print(f"artifact: {path.name}")
    for split in ("train", "validation", "test"):
        part = [r for r in rows if splits.get(r["resume_id"]) == split]
        if not part:
            continue
        line = ", ".join(
            f"{m}={sum(r[m] for r in part if r.get(m) is not None)/len(part):.4f}" for m in METRICS if m in part[0]
        )
        print(f"{split:10s} n={len(part):3d} {line}")
        if split == "test":
            for m in ("ndcg_at_5", "mrr"):
                lo, hi = ci([r[m] for r in part])
                print(f"           test {m} 95% CI [{lo:.4f}, {hi:.4f}]")
            stages = list((part[0].get("stages") or {}).keys())
            for st in stages:
                vals = stage_values(part, st, "ndcg_at_5")
                if vals:
                    print(f"           stage {st:22s} nDCG@5={sum(vals)/len(vals):.4f}")


if __name__ == "__main__":
    main()
