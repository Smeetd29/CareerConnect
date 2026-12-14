"""Run from backend with python -m scripts.benchmark_ai (offline by default)."""

import argparse
import io
import json
import os
import sys
from collections import defaultdict
from contextlib import ExitStack
from functools import wraps
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch


def resume_pdf(text):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject(key): NameObject(value) for key, value in {
        "/Type": "/Font", "/Subtype": "/Type1", "/BaseFont": "/Helvetica",
    }.items()})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    lines = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").splitlines()
    stream = DecodedStreamObject()
    stream.set_data(("BT /F1 11 Tf 50 740 Td 15 TL " + " T* ".join(
        f"({line}) Tj" for line in lines
    ) + " ET").encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def _setup_offline_django():
    os.environ.update(
        DJANGO_SETTINGS_MODULE="job.settings", PYTHON_DOTENV_DISABLED="1",
        DATABASE_URL="sqlite:///:memory:", DEBUG="False", USE_S3_STORAGE="False",
        USE_REDIS_CACHE="False", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
    )
    sys.argv.append("benchmark-test-settings")
    import django

    django.setup()


def startup(legacy_imports):
    environment_names = ("USE_TF", "USE_TORCH", "TOKENIZERS_PARALLELISM")
    original_flags = {name: os.environ.get(name) for name in environment_names}
    started = perf_counter()
    _setup_offline_django()
    from django.test import override_settings
    from application.ai import pipeline
    from application.ai.matching import SentenceTransformerEmbedding

    settings_ms = (perf_counter() - started) * 1000
    if legacy_imports:
        for name, value in original_flags.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    durations = {"django_setup_ms": settings_ms}

    def timed(label, operation, *args, **kwargs):
        started = perf_counter()
        try:
            return operation(*args, **kwargs)
        finally:
            durations[label] = (perf_counter() - started) * 1000

    load_model = SentenceTransformerEmbedding._load_model
    encode = SentenceTransformerEmbedding.encode

    def measure_load(embedder):
        if legacy_imports:
            timed("imports_ms", pipeline.import_model_libraries)
        return timed("model_load_ms", load_model, embedder)

    def measure_encode(embedder, *args, **kwargs):
        return timed("first_embedding_ms", encode, embedder, *args, **kwargs)

    started = perf_counter()
    if not legacy_imports:
        timed("imports_ms", pipeline.import_model_libraries)
    worker_started = perf_counter()
    with override_settings(AI_PRELOAD_MODELS=True), patch.object(
        SentenceTransformerEmbedding, "_load_model", measure_load
    ), patch.object(SentenceTransformerEmbedding, "encode", measure_encode):
        worker = pipeline.start_model_preload()
        if worker is not None:
            worker.join(timeout=240)
    state = pipeline.model_preload_state()
    durations["worker_preload_ms"] = (perf_counter() - worker_started) * 1000
    durations["preload_to_ready_ms"] = (perf_counter() - started) * 1000
    print(json.dumps({
        "mode": "legacy-worker-imports" if legacy_imports else "master-imports",
        "models": state,
        "flags": {name: os.environ.get(name) for name in environment_names},
        **{label: round(value, 3) for label, value in durations.items()},
    }), flush=True)
    if state != "ready":
        raise SystemExit("The local model did not finish warming up.")


def offline(route, preload):
    _setup_offline_django()
    from django.core.cache import cache
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.core.management import call_command
    from django.db import connection
    from django.test import override_settings
    from django.test.utils import CaptureQueriesContext
    from rest_framework.test import APIClient

    from agents.graph import execute_screening_agent
    from agents.models import AutoApplySettings, DigestSubscription, ScreeningAgentSettings
    from agents.tasks import run_manual_auto_apply
    from agents.tools import score_candidate
    from application.ai import autofill, extraction, intelligence, matching, parsing, pipeline, ranking
    from application.models import Application
    from jobs.models import Job
    from users.models import CandidateProfile, RecruiterProfile, User

    stages = defaultdict(float)

    def timed(stage, original):
        @wraps(original)
        def wrapper(*args, **kwargs):
            started = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                stages[stage] += (perf_counter() - started) * 1000
        return wrapper

    def sql(execute, sql, params, many, context):
        return timed("db_ms", execute)(sql, params, many, context)

    def measure(name, phase, work):
        stages.clear()
        with CaptureQueriesContext(connection) as queries, connection.execute_wrapper(sql):
            started = perf_counter()
            result = work()
            elapsed = (perf_counter() - started) * 1000
        status = getattr(result, "status_code", 200)
        if status >= 400 or (isinstance(result, dict) and "error" in result):
            raise RuntimeError(f"{name} failed: {getattr(result, 'data', result)}")
        print(json.dumps({"route": name, "phase": phase, "wall_ms": round(elapsed, 3),
                          "status": status, "queries": len(queries),
                          **{key: round(value, 3) for key, value in stages.items()}}), flush=True)
        return result

    with TemporaryDirectory() as media, ExitStack() as stack:
        stack.enter_context(override_settings(
            MEDIA_ROOT=media, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        ))
        stack.enter_context(patch("application.ai.tasks.rebuild_faiss_index_task.delay"))
        stack.enter_context(patch("agents.tasks.run_screening_agent.delay"))
        stack.enter_context(patch("agents.tasks.run_scheduling_agent.delay"))
        stack.enter_context(patch.object(run_manual_auto_apply, "apply_async"))
        stack.enter_context(patch("application.ai.llm.is_configured", return_value=False))
        for stage, owner, names in (
            ("parse_ms", parsing.ResumeParser, ("parse",)),
            ("parse_ms", pipeline, ("load_text",)),
            ("parse_ms", autofill, ("load_text",)),
            ("skills_ms", extraction.SkillExtractionPipeline, ("extract",)),
            ("emb_ms", matching.SentenceTransformerEmbedding, ("embed_batch",)),
            ("faiss_ms", matching.FaissRetriever, ("search",)),
            ("rank_ms", ranking.LightGBMRanker, ("score",)),
            ("fallback_rank_ms", ranking.WeightedFallbackScorer, ("score",)),
            ("provider_ms", intelligence, ("_call_provider",)),
        ):
            for name in names:
                if hasattr(owner, name):
                    stack.enter_context(patch.object(owner, name, timed(stage, getattr(owner, name))))
        original_embed_text = matching.SentenceTransformerEmbedding.embed_text

        def time_single_embedding(self, text):
            initial = stages["emb_ms"]
            started = perf_counter()
            try:
                return original_embed_text(self, text)
            finally:
                stages["emb_ms"] = initial + (perf_counter() - started) * 1000

        stack.enter_context(patch.object(matching.SentenceTransformerEmbedding, "embed_text", time_single_embedding))
        call_command("migrate", verbosity=0, interactive=False)
        recruiter = User.objects.create(username="benchmark-employer", is_recruiter=True)
        RecruiterProfile.objects.create(user=recruiter, company_name="Benchmark Company")
        ScreeningAgentSettings.objects.create(recruiter=recruiter, enabled=True, auto_execute_extreme_scores=False)
        pdf = resume_pdf("Alex Smith\nalex@example.com\n\nSUMMARY\nBackend engineer\n\nSKILLS\n"
                         "Python, Django, PostgreSQL, Docker\n\nPROJECTS\nExample API | Python, Django\n"
                         "Built a REST API using Python and Django.\n\nEDUCATION\nB.Tech in Computer Science")

        candidates = []
        for i in range(4):
            user = User.objects.create(username=f"benchmark-candidate-{i}", is_candidate=True, email=f"bench{i}@example.com")
            CandidateProfile.objects.create(user=user, resume=SimpleUploadedFile("benchmark.pdf", pdf))
            AutoApplySettings.objects.create(user=user, enabled=True, min_score_threshold=1, daily_cap=2)
            DigestSubscription.objects.create(user=user, frequency="weekly")
            candidates.append(user)
        jobs = [Job.objects.create(recruiter=recruiter, title=f"Python developer {i}", category="Engineering", pay_amount=100000,
                                   description="Required Skills\nPython, Django and PostgreSQL.\n"
                                               f"Develop REST APIs for team {i}.") for i in range(12)]
        apps = [Application.objects.create(job=jobs[0], candidate=user, full_name="Alex Smith",
                                           email=user.email, graduation_year=2027, status="PENDING")
                for user in candidates[:2]]

        def client(user):
            api = APIClient()
            api.force_authenticate(user=user)
            return api

        candidate, recruiter_client = client(candidates[0]), client(recruiter)
        scenarios = {
            "recommendations": lambda i: candidate.get("/api/ai/recommendations/"),
            "match": lambda i: score_candidate(Application.objects.select_related(
                "candidate__candidate_profile", "job").get(pk=apps[0].pk), jobs[0]),
            "insights": lambda i: candidate.post("/api/profile/insights/", {}, format="json"),
            "job-insights": lambda i: candidate.post("/api/profile/insights/", {"job_id": jobs[0].pk}, format="json"),
            "summarize": lambda i: recruiter_client.post(f"/api/applications/{apps[0].pk}/summarize/", {}, format="json"),
            "autofill": lambda i: candidate.post("/api/applications/autofill/", {"use_profile_resume": True}, format="json"),
            "auto-apply": lambda i: client(candidates[2+i]).post("/api/agents/auto-apply/run-now/", {}, format="json"),
            "screening": lambda i: execute_screening_agent(apps[i].pk),
            "screening-queue": lambda i: recruiter_client.get("/api/agents/screening/queue/"),
            "digest": lambda i: client(candidates[2+i]).post("/api/agents/digest/send-now/", {}, format="json"),
            "scheduling": lambda i: recruiter_client.post("/api/agents/scheduling/propose/", {
                "application_id": apps[i].pk,
            }, format="json"),
        }
        for name in scenarios if route == "all" else [route]:
            cache.clear()
            pipeline.MatchingPipeline._default_instance = None
            matching._MODEL_CACHE.clear()
            matching._MODEL_RETRY_AFTER.clear()
            if name == "recommendations" and preload:
                measure("model-preload", "startup", lambda: pipeline.MatchingPipeline.get_default().embedding.embed_batch(["model warmup"]))
            for i, phase in enumerate(("cold", "warm")):
                result = measure(name, phase, lambda: scenarios[name](i))
                if name == "auto-apply" and result.status_code == 202:
                    run_id = result.data["run_id"]
                    measure("auto-apply-worker", phase, lambda: run_manual_auto_apply.run(run_id))
                    status = measure("auto-apply-status", phase, lambda: client(candidates[2+i]).get(
                        f"/api/agents/auto-apply/runs/{run_id}/"
                    ))
                    if status.data["status"] != "completed":
                        raise RuntimeError(f"Unexpected auto-apply result: {status.data}")


def paid_insights():
    from django.conf import settings
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "job.settings")
    from application.ai import llm
    from application.ai.intelligence import _call_provider

    if settings.LLM_PROVIDER != "anthropic" or not llm.is_configured():
        raise SystemExit("Set a real ANTHROPIC_API_KEY before running the paid timing command.")
    client = llm.get_client().with_options(max_retries=0)
    with patch.object(llm, "get_client", return_value=client):
        for phase in ("cold-connection", "reused-connection"):
            _, metrics = _call_provider(
                "Skills: Python, Django, PostgreSQL.\nProjects: Built a Django API for a library.",
                "Backend developer", "Required Skills\nPython and SQL. Build and test web APIs.",
            )
            print(json.dumps({"phase": phase, **metrics}), flush=True)


def groq_smoke():
    from django.conf import settings

    from application.ai import llm

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "job.settings")
    if settings.LLM_PROVIDER != "groq" or not llm.is_configured():
        raise SystemExit("Set LLM_PROVIDER=groq and your GROQ_API_KEY before running the smoke command.")
    client = llm._get_groq_client().with_options(max_retries=0)
    with patch.object(llm, "_get_groq_client", return_value=client):
        text, metrics = llm.generate_text("Reply with the single word OK.", route="groq_smoke", max_tokens=128)
    print(json.dumps({"text": text, **metrics}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", nargs="?", default="all", choices=(
        "all", "recommendations", "match", "insights", "job-insights", "summarize", "autofill",
        "auto-apply", "screening", "screening-queue", "digest", "scheduling",
    ))
    parser.add_argument("--preload", action="store_true", help="Warm the model before the recommendation request.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--paid-insights", action="store_true", help="Authorize two billable Claude requests.")
    mode.add_argument("--startup", action="store_true", help="Measure startup stages using local model weights.")
    mode.add_argument("--groq-smoke", action="store_true", help="Send one synthetic request to the configured Groq account.")
    parser.add_argument("--legacy-imports", action="store_true", help="Measure prior worker-side imports with the original environment flags.")
    args = parser.parse_args()
    if args.legacy_imports and not args.startup:
        parser.error("--legacy-imports requires --startup")
    if args.startup:
        startup(args.legacy_imports)
    elif args.groq_smoke:
        groq_smoke()
    elif args.paid_insights:
        paid_insights()
    else:
        offline(args.route, args.preload)
