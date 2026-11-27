from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from django.test import override_settings


@pytest.fixture(scope="session", autouse=True)
def isolate_backend_tests(django_test_environment):
    """Keep fixture creation from writing media or scheduling a full catalog rebuild."""
    with TemporaryDirectory(prefix="careerconnect-tests-") as workspace:
        with override_settings(
            PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
            MEDIA_ROOT=Path(workspace) / "media",
            FAISS_INDEX_DIR=Path(workspace) / "faiss",
        ), patch("application.ai.tasks.rebuild_faiss_index_task.delay"):
            yield
