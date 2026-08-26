from __future__ import annotations

import sys
from pathlib import Path

import pytest


SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT / "src"))

from reliable_multi_agent_runtime.api_server import create_application  # noqa: E402


def test_environment_factory_requires_explicit_secret(monkeypatch) -> None:
    monkeypatch.delenv("RELIABLE_RUNTIME_API_KEY", raising=False)
    with pytest.raises(ValueError, match="API_KEY is required"):
        create_application()


def test_environment_factory_builds_separate_stores(
    monkeypatch, tmp_path: Path
) -> None:
    runtime_database = tmp_path / "runtime.sqlite"
    job_database = tmp_path / "api_jobs.sqlite"
    monkeypatch.setenv(
        "RELIABLE_RUNTIME_API_KEY", "test_environment_key_1234567890"
    )
    monkeypatch.setenv("RELIABLE_RUNTIME_DATABASE", str(runtime_database))
    monkeypatch.setenv(
        "RELIABLE_RUNTIME_API_JOB_DATABASE", str(job_database)
    )
    monkeypatch.setenv("RELIABLE_RUNTIME_API_WORKERS", "1")
    monkeypatch.setenv("RELIABLE_RUNTIME_API_QUEUE_CAPACITY", "3")

    app = create_application()

    assert app.state.runtime.store.database_path == runtime_database
    assert app.state.api_job_store.database_path == job_database
    assert app.state.async_workflow_queue.worker_count == 1
    assert app.state.async_workflow_queue.queue.maxsize == 3
