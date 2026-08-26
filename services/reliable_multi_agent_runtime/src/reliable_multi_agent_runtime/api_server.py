"""Environment-driven Uvicorn application factory for the optional API extra."""

from __future__ import annotations

import os
from pathlib import Path

from .api_adapter import ApiAdapterConfig, create_app
from .runtime import ReliableMultiAgentRuntime


def _positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


def _positive_float(name: str, default: float) -> float:
    raw = os.environ.get(name, str(default))
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def create_application():
    """Build the API without embedding credentials or storage locations."""

    api_key = os.environ.get("RELIABLE_RUNTIME_API_KEY", "")
    if not api_key:
        raise ValueError("RELIABLE_RUNTIME_API_KEY is required")

    runtime_database = Path(
        os.environ.get("RELIABLE_RUNTIME_DATABASE", "work/runtime.sqlite")
    )
    api_job_database = Path(
        os.environ.get("RELIABLE_RUNTIME_API_JOB_DATABASE", "work/api_jobs.sqlite")
    )
    runtime = ReliableMultiAgentRuntime(runtime_database)
    return create_app(
        runtime,
        ApiAdapterConfig(
            api_key=api_key,
            job_database_path=api_job_database,
            worker_count=_positive_int("RELIABLE_RUNTIME_API_WORKERS", 2),
            queue_capacity=_positive_int(
                "RELIABLE_RUNTIME_API_QUEUE_CAPACITY", 16
            ),
            shutdown_timeout_seconds=_positive_float(
                "RELIABLE_RUNTIME_API_SHUTDOWN_TIMEOUT_SECONDS", 5.0
            ),
        ),
    )


__all__ = ["create_application"]
