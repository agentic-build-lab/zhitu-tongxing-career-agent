"""Rerunnable single-process synthetic load evidence for the local runtime.

The fixed client-concurrency steps are 1, 10, 50, and 100.  Results describe
only this process, host, Python interpreter, and SQLite database file.  They are
not a production SLA, capacity plan, or distributed-concurrency measurement.
"""

from __future__ import annotations

import json
import os
import platform
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from typing import Any, Sequence

from .bounded_executor import (
    BoundedWorkflowExecutor,
    ExecutionContext,
    ExecutionResult,
    ExecutionStatus,
)
from .runtime import ReliableMultiAgentRuntime


CONCURRENCY_STEPS = (1, 10, 50, 100)


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 6)
    position = (len(ordered) - 1) * fraction
    lower_index = int(position)
    upper_index = min(lower_index + 1, len(ordered) - 1)
    weight = position - lower_index
    value = (
        ordered[lower_index] * (1.0 - weight)
        + ordered[upper_index] * weight
    )
    return round(value, 6)


def _latency_summary(values: list[float], scope: str) -> dict[str, Any]:
    return {
        "scope": scope,
        "sample_count": len(values),
        "p50": _percentile(values, 0.50),
        "p95": _percentile(values, 0.95),
        "p99": _percentile(values, 0.99),
        "unit": "milliseconds",
    }


def _workflow_operation(
    runtime: ReliableMultiAgentRuntime,
    task_id: str,
    synthetic_work_seconds: float,
):
    def operation(context: ExecutionContext) -> dict[str, Any]:
        # Hold the bounded slot for a small deterministic interval so the fixed
        # arrival waves exercise queue admission rather than only submit speed.
        context.sleep(synthetic_work_seconds)
        state = runtime.create_workflow(
            task_id,
            "Synthetic local capacity evidence with deterministic fixtures",
        )
        context.checkpoint()
        state = runtime.build_plan(task_id, state.revision)
        context.checkpoint()
        state = runtime.research_parallel(
            task_id,
            state.revision,
            ["event_sourcing"],
            timeout_seconds=max(0.001, context.remaining_seconds),
            cancellation_token=context.cancellation_token,
        )
        context.checkpoint()
        outcome = runtime.execute_tool(
            task_id,
            state.revision,
            "lookup_fixture",
            {"fixture_key": "local_demo"},
            f"{task_id}_read_effect",
        )
        context.checkpoint()
        state = runtime.review(task_id, outcome.state.revision)
        replayed = runtime.replay_and_verify(task_id)
        return {
            "workflow_status": state.status.value,
            "workflow_revision": state.revision,
            "event_count": len(runtime.store.list_events(task_id)),
            "replay_verified": replayed.to_dict() == state.to_dict(),
            "replay_revision": replayed.revision,
        }

    return operation


def _run_step(
    runtime: ReliableMultiAgentRuntime,
    *,
    run_id: str,
    client_concurrency: int,
    task_count: int,
    max_in_flight: int,
    max_waiting_queue: int,
    deadline_seconds: float,
    synthetic_work_seconds: float,
) -> dict[str, Any]:
    executor = BoundedWorkflowExecutor(max_in_flight, max_waiting_queue)
    results: list[ExecutionResult] = []
    started_at = time.perf_counter()
    with ThreadPoolExecutor(
        max_workers=client_concurrency,
        thread_name_prefix=f"load_client_{client_concurrency:03d}",
    ) as clients:
        for wave_start in range(0, task_count, client_concurrency):
            indexes = list(
                range(
                    wave_start,
                    min(wave_start + client_concurrency, task_count),
                )
            )
            barrier = Barrier(len(indexes) + 1)

            def submit_after_barrier(task_index: int):
                task_id = (
                    f"{run_id}_c{client_concurrency:03d}_t{task_index:04d}"
                )
                barrier.wait()
                return executor.submit(
                    task_id,
                    _workflow_operation(
                        runtime, task_id, synthetic_work_seconds
                    ),
                    deadline_seconds=deadline_seconds,
                )

            submission_futures = [
                clients.submit(submit_after_barrier, task_index)
                for task_index in indexes
            ]
            barrier.wait()
            tickets = [future.result() for future in submission_futures]
            results.extend(
                ticket.future.result(timeout=deadline_seconds + 15.0)
                for ticket in tickets
            )
    elapsed_seconds = time.perf_counter() - started_at
    executor.shutdown()

    counts = {
        status.value: sum(result.status is status for result in results)
        for status in ExecutionStatus
    }
    all_latencies = [result.latency_ms for result in results]
    admitted_latencies = [
        result.latency_ms
        for result in results
        if result.status is not ExecutionStatus.REJECTED
    ]
    replay_passed = sum(
        bool(result.output and result.output.get("replay_verified"))
        for result in results
    )
    replay_attempted = sum(
        result.output is not None and "replay_verified" in result.output
        for result in results
    )
    return {
        "client_concurrency": client_concurrency,
        "task_count": task_count,
        "elapsed_seconds": round(elapsed_seconds, 6),
        "throughput_tasks_per_second": round(
            task_count / elapsed_seconds, 6
        ),
        "successful_workflows_per_second": round(
            counts[ExecutionStatus.SUCCESS.value] / elapsed_seconds, 6
        ),
        "latency_ms": _latency_summary(
            all_latencies,
            "all_submission_results_including_fast_overload_rejections",
        ),
        "admitted_latency_ms": _latency_summary(
            admitted_latencies,
            "admitted_submission_results_only",
        ),
        "counts": {
            "success": counts[ExecutionStatus.SUCCESS.value],
            "rejected": counts[ExecutionStatus.REJECTED.value],
            "timed_out": counts[ExecutionStatus.TIMED_OUT.value],
            "cancelled": counts[ExecutionStatus.CANCELLED.value],
            "error": counts[ExecutionStatus.ERROR.value],
            "sqlite_lock_errors": sum(
                result.sqlite_lock_error for result in results
            ),
            "event_replay_attempted": replay_attempted,
            "event_replay_passed": replay_passed,
        },
        "backpressure": executor.stats_snapshot(),
        "task_results": [result.to_dict() for result in results],
    }


def run_load_benchmark(
    *,
    database_path: Path,
    output_path: Path,
    run_id: str,
    task_count_per_step: int,
    max_in_flight: int,
    max_waiting_queue: int,
    deadline_seconds: float,
    synthetic_work_seconds: float,
) -> dict[str, Any]:
    """Run all fixed steps and persist the raw JSON evidence atomically."""

    if task_count_per_step < max(CONCURRENCY_STEPS):
        raise ValueError(
            "task_count_per_step must be at least 100 so the 100-client step "
            "contains one complete simultaneous arrival wave"
        )
    if synthetic_work_seconds < 0:
        raise ValueError("synthetic_work_seconds must not be negative")
    database_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    runtime = ReliableMultiAgentRuntime(database_path)
    run_instance_id = (
        f"{run_id}_"
        f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}_p{os.getpid()}"
    )
    benchmark_started = time.perf_counter()
    steps = [
        _run_step(
            runtime,
            run_id=run_instance_id,
            client_concurrency=client_concurrency,
            task_count=task_count_per_step,
            max_in_flight=max_in_flight,
            max_waiting_queue=max_waiting_queue,
            deadline_seconds=deadline_seconds,
            synthetic_work_seconds=synthetic_work_seconds,
        )
        for client_concurrency in CONCURRENCY_STEPS
    ]
    generated_at = datetime.now(UTC).isoformat()
    document: dict[str, Any] = {
        "contract_version": "local_bounded_load_evidence_v1",
        "artifact_status": (
            "implemented_by_codex_assistance_pending_candidate_review"
        ),
        "generated_at_utc": generated_at,
        "run_id": run_id,
        "run_instance_id": run_instance_id,
        "scope_statement": (
            "single-process synthetic local SQLite evidence; not a production "
            "SLA, distributed benchmark, customer workload, or capacity promise"
        ),
        "fixed_client_concurrency_steps": list(CONCURRENCY_STEPS),
        "environment": {
            "python_version": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "logical_cpu_count": os.cpu_count(),
            "sqlite_version": sqlite3.sqlite_version,
            "process_id": os.getpid(),
            "single_process": True,
            "storage": "one_local_sqlite_database_file",
            "provider": "deterministic_local_fixture",
            "network_required": False,
            "third_party_python_packages_required": False,
        },
        "configuration": {
            "task_count_per_step": task_count_per_step,
            "max_in_flight": max_in_flight,
            "max_waiting_queue": max_waiting_queue,
            "submission_deadline_seconds": deadline_seconds,
            "synthetic_work_seconds": synthetic_work_seconds,
            "database_path": str(database_path.resolve()),
        },
        "total_elapsed_seconds": round(
            time.perf_counter() - benchmark_started, 6
        ),
        "steps": steps,
        "aggregate_counts": {
            name: sum(step["counts"][name] for step in steps)
            for name in (
                "success",
                "rejected",
                "timed_out",
                "cancelled",
                "error",
                "sqlite_lock_errors",
                "event_replay_attempted",
                "event_replay_passed",
            )
        },
    }
    temporary_path = output_path.with_suffix(output_path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    temporary_path.replace(output_path)
    return document


def add_load_arguments(parser: Any) -> None:
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--run-id",
        default=datetime.now(UTC).strftime("local_load_%Y%m%dT%H%M%SZ"),
    )
    parser.add_argument("--tasks-per-step", type=int, default=100)
    parser.add_argument("--max-in-flight", type=int, default=8)
    parser.add_argument("--max-waiting-queue", type=int, default=16)
    parser.add_argument("--deadline-seconds", type=float, default=5.0)
    parser.add_argument("--synthetic-work-ms", type=float, default=10.0)


def run_from_arguments(args: Any) -> dict[str, Any]:
    result = run_load_benchmark(
        database_path=args.db,
        output_path=args.output,
        run_id=args.run_id,
        task_count_per_step=args.tasks_per_step,
        max_in_flight=args.max_in_flight,
        max_waiting_queue=args.max_waiting_queue,
        deadline_seconds=args.deadline_seconds,
        synthetic_work_seconds=args.synthetic_work_ms / 1000.0,
    )
    return {
        "artifact_status": result["artifact_status"],
        "scope_statement": result["scope_statement"],
        "run_id": result["run_id"],
        "run_instance_id": result["run_instance_id"],
        "fixed_client_concurrency_steps": result[
            "fixed_client_concurrency_steps"
        ],
        "aggregate_counts": result["aggregate_counts"],
        "output": str(args.output.resolve()),
    }


__all__: Sequence[str] = (
    "CONCURRENCY_STEPS",
    "add_load_arguments",
    "run_from_arguments",
    "run_load_benchmark",
)
