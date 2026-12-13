"""Does a real cross-encoder order jobs better than the lexical proxy?

Usage (from backend/): python -m eval.scripts.reranker_compare <model|proxy> [max_candidates]
(local model files only; set HF_HUB_OFFLINE=1 to guarantee no download)
Held-out test candidates only. Reports reranker-stage metrics (the stage the
cross-encoder controls) and final metrics (skewed: the ranker was trained on proxy scores).
"""
import csv
import json
import statistics
import sys
import time
from pathlib import Path

backend = Path(__file__).resolve().parents[2]
for p in (backend.parent, backend, backend / "eval"):
    sys.path.insert(0, str(p))

from eval.src.data_loader import GoldenDataLoader
from eval.src.recommendation_evaluator import RecommendationEvaluator, _calculate_ranking_stage_metrics
from application.ai.matching import CrossEncoderReranker

model = sys.argv[1]
limit = int(sys.argv[2]) if len(sys.argv) > 2 else None
eval_root = backend / "eval"
splits = {r["candidate_id"]: r["split"] for r in csv.DictReader(open(eval_root / "datasets/golden_candidate_splits.csv"))}
test_ids = sorted(cid for cid, s in splits.items() if s == "test")[:limit]

ev = RecommendationEvaluator(loader=GoldenDataLoader(dataset_dir=eval_root / "datasets"))
ev._ensure_pipeline()
if model != "proxy":
    ev.pipeline.reranker = CrossEncoderReranker(model_name=model, lazy_load=False)
    assert ev.pipeline.reranker._model is not None, "model failed to load (local only)"

orig = ev.pipeline.reranker.score_pairs
ce_ms = []
def timed(pairs):
    t = time.perf_counter(); out = orig(pairs); ce_ms.append((time.perf_counter() - t) * 1000); return out
ev.pipeline.reranker.score_pairs = timed

stage = {"dense": [], "reranker": [], "final": []}
scores_by_pair = {}
for cid in test_ids:
    r = ev.evaluate_candidate(cid)
    for name, ids in (("dense", r.stages.raw_retrieved_ids), ("reranker", r.stages.reranked_ids), ("final", r.stages.scored_ids)):
        stage[name].append(_calculate_ranking_stage_metrics(ids, set(r.relevant_job_ids), r.graded_relevance))
    # reranked position per job, for the independent-label check
    for pos, jid in enumerate(r.stages.reranked_ids):
        scores_by_pair[(cid, jid)] = -pos

print(f"model={model} candidates={len(test_ids)}")
for name, rows in stage.items():
    print(f"  {name:9s} nDCG@5={statistics.mean(x['ndcg_at_5'] for x in rows):.4f} "
          f"nDCG@10={statistics.mean(x['ndcg_at_10'] for x in rows):.4f} MRR={statistics.mean(x['mrr'] for x in rows):.4f} "
          f"R@20={statistics.mean(x['recall_at_20'] for x in rows):.4f}")
ce_sorted = sorted(ce_ms)
print(f"  score_pairs ms/candidate: p50={ce_sorted[len(ce_sorted)//2]:.0f} max={ce_sorted[-1]:.0f}")

# Independent labels (Claude, blind; not human): Spearman of reranker order vs grade.
lab = list(csv.DictReader(open(eval_root / "datasets/independent/sample_v1_claude_labels.csv", encoding="utf-8")))
cases = json.load(open(eval_root / "datasets/independent/sample_v1_cases.json", encoding="utf-8"))
case_list = cases["cases"] if isinstance(cases, dict) else cases
key_of = {c.get("case_id") or c.get("match_id"): (c["resume_id"], c["job_id"]) for c in case_list}
xs, ys = [], []
for row in lab:
    cid = row.get("case_id") or row.get("match_id")
    pair = key_of.get(cid)
    if pair and pair in scores_by_pair:
        xs.append(scores_by_pair[pair]); ys.append(float(row.get("claude_grade") or row.get("grade")))
def ranks(v):
    order = sorted(range(len(v)), key=lambda i: v[i]); out = [0.0] * len(v); i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]: j += 1
        for k in range(i, j + 1): out[order[k]] = (i + j) / 2
        i = j + 1
    return out
if len(xs) >= 5:
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    print(f"  independent-label Spearman (reranker position vs Claude grade, n={len(xs)}): {num/den:.3f}")
else:
    print(f"  independent-label pairs matched: {len(xs)} (too few)")
