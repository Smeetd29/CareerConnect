"""Compare cached MiniLM Torch and ONNX embeddings offline on 50 synthetic texts."""

import argparse
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from application.ai.tests.matching_fixtures import embedding_comparison_texts


DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def embed(backend, model_path, output):
    start = perf_counter()
    from sentence_transformers import SentenceTransformer
    import numpy as np

    imported = perf_counter()
    options = {"model_kwargs": {"provider": "CPUExecutionProvider", "export": False}} if backend == "onnx" else {}
    model = SentenceTransformer(model_path, backend=backend, device="cpu", local_files_only=True, **options)
    loaded = perf_counter()
    resumes, jobs = embedding_comparison_texts()
    vectors = model.encode(resumes + jobs, normalize_embeddings=True, show_progress_bar=False)
    finished = perf_counter()
    np.savez(output, vectors=vectors, milliseconds=np.array([imported - start, loaded - imported, finished - loaded]) * 1000)


def compare(torch_model, onnx_model):
    missing = [name for name in ("sentence_transformers", "onnxruntime", "optimum") if find_spec(name) is None]
    if missing:
        modules = ", ".join(missing)
        raise SystemExit(f'Missing ONNX comparison dependencies: {modules}. Use a separate environment with sentence-transformers[onnx].')

    import numpy as np

    results = {}
    with TemporaryDirectory(prefix="careerconnect-onnx-") as folder:
        for backend, model_path in (("torch", torch_model), ("onnx", onnx_model)):
            path = Path(folder) / f"{backend}.npz"
            subprocess.run(
                [sys.executable, "-m", "scripts.compare_onnx", "--worker", backend, model_path, str(path)],
                check=True,
            )
            with np.load(path) as data:
                results[backend] = (data["vectors"], data["milliseconds"])

    torch_vectors, torch_time = results["torch"]
    onnx_vectors, onnx_time = results["onnx"]
    similarities = np.clip(np.sum(torch_vectors * onnx_vectors, axis=1), -1, 1)
    num_resumes = len(embedding_comparison_texts()[0])

    def top_jobs(vectors):
        scores = vectors[:num_resumes] @ vectors[num_resumes:].T
        return np.argsort(-scores, axis=1, kind="stable")[:, :10]

    overlaps = [len(set(a) & set(b)) / 10 for a, b in zip(top_jobs(torch_vectors), top_jobs(onnx_vectors))]
    keys = ("import_ms", "model_load_ms", "inference_ms")
    print(json.dumps({
        "texts": len(similarities),
        "cosine_similarity_mean": float(np.mean(similarities)),
        "cosine_similarity_min": float(np.min(similarities)),
        "top_10_overlap_mean": float(np.mean(overlaps)),
        "top_10_overlap_min": float(np.min(overlaps)),
        "torch": dict(zip(keys, torch_time.round(3).tolist())),
        "onnx": dict(zip(keys, onnx_time.round(3).tolist())),
    }, indent=2))


if __name__ == "__main__":
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    os.environ.setdefault("USE_TF", "0")
    os.environ.setdefault("USE_TORCH", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--torch-model", default=DEFAULT_MODEL, help="Locally cached model ID or path.")
    parser.add_argument("--onnx-model", default=DEFAULT_MODEL, help="Local model path or cache containing the ONNX export.")
    parser.add_argument("--worker", nargs=3, metavar=("BACKEND", "MODEL", "OUTPUT"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        embed(*args.worker)
    else:
        compare(args.torch_model, args.onnx_model)
