import json
import subprocess
import sys
from pathlib import Path

from job.celery import app

# A fresh process, like a real worker: in this one other tests may already have imported the tasks.
LIST_TASKS = """
import json
from job.celery import app
app.loader.import_default_modules()
print("TASKS=" + json.dumps(sorted(app.tasks)))
"""


def test_worker_knows_every_task_the_app_sends():
    backend = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, "-c", LIST_TASKS], cwd=backend, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    line = next(line for line in result.stdout.splitlines() if line.startswith("TASKS="))
    registered = set(json.loads(line.removeprefix("TASKS=")))

    scheduled = {entry["task"] for entry in app.conf.beat_schedule.values()}
    sent_by_app = {
        "application.ai.tasks.rebuild_faiss_index_task",
        "application.tasks.send_application_email",
        "agents.tasks.run_screening_agent",
        "agents.tasks.run_scheduling_agent",
        "agents.tasks.run_manual_auto_apply",
    }
    assert (scheduled | sent_by_app) - registered == set()
