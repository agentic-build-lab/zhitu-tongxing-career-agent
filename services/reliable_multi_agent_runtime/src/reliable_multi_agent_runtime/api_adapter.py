"""Optional authenticated FastAPI boundary with a bounded async job queue.

The API owns transport, admission, and job lifecycle only.  The synchronous
``ReliableMultiAgentRuntime`` remains authoritative for workflow revisions,
events, tool policy, and replay.  Blocking local work is isolated with
``asyncio.to_thread`` so the ASGI event loop is not blocked by SQLite or the
deterministic provider.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Mapping

from fastapi import Depends, FastAPI, Header, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field

from .capabilities import CancellationToken
from .contracts import TERMINAL_STATUSES, JsonObject, canonical_json, stable_hash
from .errors import WorkflowCancelled, WorkflowNotFound, WorkflowTimedOut
from .observability import MetricRegistry
from .runtime import ReliableMultiAgentRuntime


class ApiJobStatus(str, Enum):
    ACCEPTED = "accepted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    FAILED = "failed"
    REJECTED = "rejected"


TERMINAL_API_STATUSES = {
    ApiJobStatus.SUCCEEDED,
    ApiJobStatus.CANCELLED,
    ApiJobStatus.TIMED_OUT,
    ApiJobStatus.FAILED,
    ApiJobStatus.REJECTED,
}


class WorkflowSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")
    goal: str = Field(min_length=1, max_length=2000)
    queries: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        min_length=1, max_length=8
    )
    fixture_key: str = Field(default="api_demo", min_length=1, max_length=128)
    timeout_seconds: float = Field(default=2.0, ge=0.05, le=30.0)


@dataclass(frozen=True, slots=True)
class ApiJob:
    job_id: str
    idempotency_key: str
    request_hash: str
    task_id: str
    request: JsonObject
    status: ApiJobStatus
    result: JsonObject | None
    error: JsonObject | None
    cancellation_requested: bool
    created_at: str
    updated_at: str

    def to_dict(self) -> JsonObject:
        return {
            "job_id": self.job_id,
            "task_id": self.task_id,
            "status": self.status.value,
            "result": self.result,
            "error": self.error,
            "cancellation_requested": self.cancellation_requested,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class ApiAdapterConfig:
    api_key: str
    job_database_path: Path
    worker_count: int = 2
    queue_capacity: int = 16
    shutdown_timeout_seconds: float = 5.0

    def validate(self) -> None:
        if len(self.api_key) < 16:
            raise ValueError("api_key must contain at least 16 characters")
        if self.worker_count < 1 or self.worker_count > 32:
            raise ValueError("worker_count must be between 1 and 32")
        if self.queue_capacity < 1 or self.queue_capacity > 10000:
            raise ValueError("queue_capacity must be between 1 and 10000")
        if self.shutdown_timeout_seconds <= 0:
            raise ValueError("shutdown_timeout_seconds must be positive")


class ApiJobNotFound(KeyError):
    pass


class ApiIdempotencyConflict(ValueError):
    pass


class ApiTaskConflict(ValueError):
    pass


class ApiQueueOverloaded(RuntimeError):
    def __init__(self, job: ApiJob) -> None:
        super().__init__("async job queue is full")
        self.job = job


class ApiDeadlineExceeded(RuntimeError):
    pass


class ApiCooperativeCancellation(RuntimeError):
    pass


class ApiProblem(RuntimeError):
    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        detail: str,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.headers = dict(headers or {})


class SQLiteApiJobStore:
    """Short-lived SQLite connections keep audit state thread-safe."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.database_path), timeout=10.0, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS api_jobs (
                    job_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    request_hash TEXT NOT NULL,
                    task_id TEXT NOT NULL UNIQUE,
                    request_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error_json TEXT,
                    cancellation_requested INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (
                        strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    ),
                    updated_at TEXT NOT NULL DEFAULT (
                        strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    )
                );
                CREATE INDEX IF NOT EXISTS api_jobs_status
                    ON api_jobs (status, created_at);
                """
            )
        finally:
            connection.close()

    @staticmethod
    def _from_row(row: sqlite3.Row) -> ApiJob:
        return ApiJob(
            job_id=str(row["job_id"]),
            idempotency_key=str(row["idempotency_key"]),
            request_hash=str(row["request_hash"]),
            task_id=str(row["task_id"]),
            request=dict(json.loads(row["request_json"])),
            status=ApiJobStatus(str(row["status"])),
            result=(
                dict(json.loads(row["result_json"]))
                if row["result_json"] is not None
                else None
            ),
            error=(
                dict(json.loads(row["error_json"]))
                if row["error_json"] is not None
                else None
            ),
            cancellation_requested=bool(row["cancellation_requested"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def create_or_get(
        self, idempotency_key: str, request: JsonObject
    ) -> tuple[ApiJob, bool]:
        request_hash = stable_hash(request)
        job_id = "api_job_" + stable_hash(
            {"idempotency_key": idempotency_key}
        )[:20]
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM api_jobs WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if row is not None:
                existing = self._from_row(row)
                if existing.request_hash != request_hash:
                    raise ApiIdempotencyConflict(
                        "idempotency key was reused with a different request"
                    )
                connection.execute("COMMIT")
                return existing, True
            task_row = connection.execute(
                "SELECT job_id FROM api_jobs WHERE task_id = ?",
                (request["task_id"],),
            ).fetchone()
            if task_row is not None:
                raise ApiTaskConflict("task_id already belongs to another API job")
            connection.execute(
                """
                INSERT INTO api_jobs (
                    job_id, idempotency_key, request_hash, task_id,
                    request_json, status
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    idempotency_key,
                    request_hash,
                    request["task_id"],
                    canonical_json(request),
                    ApiJobStatus.ACCEPTED.value,
                ),
            )
            row = connection.execute(
                "SELECT * FROM api_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            connection.execute("COMMIT")
            assert row is not None
            return self._from_row(row), False
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def get(self, job_id: str) -> ApiJob:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM api_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise ApiJobNotFound(job_id)
        return self._from_row(row)

    def transition(
        self,
        job_id: str,
        allowed: set[ApiJobStatus],
        status: ApiJobStatus,
        *,
        result: JsonObject | None = None,
        error: JsonObject | None = None,
    ) -> ApiJob:
        if not allowed:
            raise ValueError("allowed statuses must not be empty")
        placeholders = ",".join("?" for _ in allowed)
        parameters: list[Any] = [
            status.value,
            canonical_json(result) if result is not None else None,
            canonical_json(error) if error is not None else None,
            job_id,
            *(item.value for item in sorted(allowed, key=lambda item: item.value)),
        ]
        connection = self._connect()
        try:
            cursor = connection.execute(
                f"""
                UPDATE api_jobs
                SET status = ?, result_json = ?, error_json = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE job_id = ? AND status IN ({placeholders})
                """,
                parameters,
            )
            if cursor.rowcount != 1:
                current = self.get(job_id)
                if current.status == status:
                    return current
                raise RuntimeError(
                    f"invalid API job transition {current.status.value} -> "
                    f"{status.value}"
                )
        finally:
            connection.close()
        return self.get(job_id)

    def request_cancellation(self, job_id: str) -> ApiJob:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM api_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if row is None:
                raise ApiJobNotFound(job_id)
            current = self._from_row(row)
            if current.status in TERMINAL_API_STATUSES:
                connection.execute("COMMIT")
                return current
            next_status = (
                ApiJobStatus.CANCELLED
                if current.status is ApiJobStatus.ACCEPTED
                else current.status
            )
            connection.execute(
                """
                UPDATE api_jobs
                SET cancellation_requested = 1, status = ?,
                    error_json = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE job_id = ?
                """,
                (
                    next_status.value,
                    canonical_json(
                        {"code": "operator_cancelled", "retryable": False}
                    ),
                    job_id,
                ),
            )
            row = connection.execute(
                "SELECT * FROM api_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            connection.execute("COMMIT")
            assert row is not None
            return self._from_row(row)
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def fail_interrupted_jobs(self) -> int:
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                UPDATE api_jobs
                SET status = ?, error_json = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE status IN (?, ?)
                """,
                (
                    ApiJobStatus.FAILED.value,
                    canonical_json(
                        {
                            "code": "process_restarted",
                            "retryable": False,
                            "detail": (
                                "in-memory dispatch state was lost; inspect the "
                                "authoritative workflow before creating a new task"
                            ),
                        }
                    ),
                    ApiJobStatus.ACCEPTED.value,
                    ApiJobStatus.RUNNING.value,
                ),
            )
            return int(cursor.rowcount)
        finally:
            connection.close()


class AsyncWorkflowQueue:
    """Bounded asyncio admission with cooperative cancellation."""

    def __init__(
        self,
        runtime: ReliableMultiAgentRuntime,
        store: SQLiteApiJobStore,
        *,
        worker_count: int,
        queue_capacity: int,
        shutdown_timeout_seconds: float,
    ) -> None:
        self.runtime = runtime
        self.store = store
        self.worker_count = worker_count
        self.shutdown_timeout_seconds = shutdown_timeout_seconds
        self.queue: asyncio.Queue[str | None] = asyncio.Queue(
            maxsize=queue_capacity
        )
        self.worker_tasks: list[asyncio.Task[None]] = []
        self.tokens: dict[str, CancellationToken] = {}
        self.accepting = False
        self.active_jobs = 0
        self.peak_active_jobs = 0

    async def start(self) -> None:
        await asyncio.to_thread(self.store.fail_interrupted_jobs)
        self.accepting = True
        self.worker_tasks = [
            asyncio.create_task(self._worker(index), name=f"api_worker_{index:02d}")
            for index in range(self.worker_count)
        ]

    async def submit(
        self, idempotency_key: str, request: JsonObject
    ) -> tuple[ApiJob, bool]:
        if not self.accepting:
            raise ApiProblem(
                503,
                "api_not_ready",
                "API not ready",
                "the async queue is not accepting new work",
            )
        job, replayed = await asyncio.to_thread(
            self.store.create_or_get, idempotency_key, request
        )
        if replayed:
            return job, True
        try:
            self.queue.put_nowait(job.job_id)
        except asyncio.QueueFull:
            job = await asyncio.to_thread(
                self.store.transition,
                job.job_id,
                {ApiJobStatus.ACCEPTED},
                ApiJobStatus.REJECTED,
                error={
                    "code": "queue_overloaded",
                    "retryable": True,
                    "detail": "bounded async queue is full",
                },
            )
            raise ApiQueueOverloaded(job)
        return job, False

    async def cancel(self, job_id: str) -> ApiJob:
        job = await asyncio.to_thread(self.store.request_cancellation, job_id)
        token = self.tokens.get(job_id)
        if token is not None:
            token.cancel("operator_cancelled")
        return job

    async def _worker(self, worker_index: int) -> None:
        del worker_index
        while True:
            job_id = await self.queue.get()
            try:
                if job_id is None:
                    return
                job = await asyncio.to_thread(self.store.get, job_id)
                if job.status is not ApiJobStatus.ACCEPTED:
                    continue
                job = await asyncio.to_thread(
                    self.store.transition,
                    job_id,
                    {ApiJobStatus.ACCEPTED},
                    ApiJobStatus.RUNNING,
                )
                token = CancellationToken()
                self.tokens[job_id] = token
                latest = await asyncio.to_thread(self.store.get, job_id)
                if latest.cancellation_requested:
                    token.cancel("operator_cancelled")
                self.active_jobs += 1
                self.peak_active_jobs = max(
                    self.peak_active_jobs, self.active_jobs
                )
                try:
                    result = await asyncio.to_thread(
                        self._run_workflow, job, token
                    )
                except (ApiCooperativeCancellation, WorkflowCancelled) as exc:
                    await asyncio.to_thread(
                        self._persist_runtime_cancellation,
                        job,
                        "operator_cancelled",
                    )
                    await asyncio.to_thread(
                        self.store.transition,
                        job_id,
                        {ApiJobStatus.RUNNING},
                        ApiJobStatus.CANCELLED,
                        error={
                            "code": "operator_cancelled",
                            "retryable": False,
                            "detail": str(exc),
                        },
                    )
                except (ApiDeadlineExceeded, WorkflowTimedOut) as exc:
                    await asyncio.to_thread(
                        self._persist_runtime_timeout,
                        job,
                    )
                    await asyncio.to_thread(
                        self.store.transition,
                        job_id,
                        {ApiJobStatus.RUNNING},
                        ApiJobStatus.TIMED_OUT,
                        error={
                            "code": "job_deadline_exceeded",
                            "retryable": True,
                            "detail": str(exc),
                        },
                    )
                except Exception as exc:
                    await asyncio.to_thread(
                        self.store.transition,
                        job_id,
                        {ApiJobStatus.RUNNING},
                        ApiJobStatus.FAILED,
                        error={
                            "code": "job_execution_failed",
                            "retryable": False,
                            "exception_type": type(exc).__name__,
                        },
                    )
                else:
                    await asyncio.to_thread(
                        self.store.transition,
                        job_id,
                        {ApiJobStatus.RUNNING},
                        ApiJobStatus.SUCCEEDED,
                        result=result,
                    )
                finally:
                    self.active_jobs -= 1
                    self.tokens.pop(job_id, None)
            finally:
                self.queue.task_done()

    def _persist_runtime_cancellation(self, job: ApiJob, reason: str) -> None:
        try:
            state = self.runtime.load_state(job.task_id)
        except WorkflowNotFound:
            # RUNNING is published before the worker creates the workflow so a
            # cancellation can win that narrow race.  Create the authoritative
            # runtime record before exposing the API terminal state.
            state = self.runtime.create_workflow(
                job.task_id,
                str(job.request["goal"]),
            )
        if state.status not in TERMINAL_STATUSES:
            self.runtime.cancel(job.task_id, state.revision, reason)

    def _persist_runtime_timeout(self, job: ApiJob) -> None:
        try:
            state = self.runtime.load_state(job.task_id)
        except WorkflowNotFound:
            # Keep timeout publication ordered behind the durable runtime fact
            # even when the deadline expires before workflow creation.
            state = self.runtime.create_workflow(
                job.task_id,
                str(job.request["goal"]),
            )
        if state.status not in TERMINAL_STATUSES:
            self.runtime.record_timeout(
                job.task_id,
                state.revision,
                "api_deadline_exceeded",
                float(job.request["timeout_seconds"]),
            )

    def _run_workflow(
        self, job: ApiJob, token: CancellationToken
    ) -> JsonObject:
        request = job.request
        deadline = time.monotonic() + float(request["timeout_seconds"])

        def check_budget() -> None:
            if token.is_cancelled:
                raise ApiCooperativeCancellation(token.reason)
            if time.monotonic() >= deadline:
                raise ApiDeadlineExceeded("API job deadline exceeded")

        check_budget()
        state = self.runtime.create_workflow(
            str(request["task_id"]), str(request["goal"])
        )
        check_budget()
        state = self.runtime.build_plan(state.task_id, state.revision)
        check_budget()
        remaining = deadline - time.monotonic()
        state = self.runtime.research_parallel(
            state.task_id,
            state.revision,
            [str(item) for item in request["queries"]],
            timeout_seconds=max(0.001, remaining),
            cancellation_token=token,
        )
        check_budget()
        outcome = self.runtime.execute_tool(
            state.task_id,
            state.revision,
            "lookup_fixture",
            {"fixture_key": str(request["fixture_key"])},
            f"api_read_{job.job_id}",
        )
        check_budget()
        state = self.runtime.review(state.task_id, outcome.state.revision)
        verified = self.runtime.replay_and_verify(state.task_id)
        return {
            "task_id": state.task_id,
            "runtime_revision": state.revision,
            "runtime_status": state.status.value,
            "execution_id": outcome.execution_id,
            "event_replay_verified": verified.revision == state.revision,
        }

    async def stop(self) -> None:
        if not self.worker_tasks:
            self.accepting = False
            return
        self.accepting = False
        try:
            await asyncio.wait_for(
                self.queue.join(), timeout=self.shutdown_timeout_seconds
            )
        except TimeoutError:
            for token in tuple(self.tokens.values()):
                token.cancel("service_shutdown")
            await asyncio.wait_for(
                self.queue.join(), timeout=self.shutdown_timeout_seconds
            )
        for _ in self.worker_tasks:
            await self.queue.put(None)
        await asyncio.gather(*self.worker_tasks)
        self.worker_tasks.clear()


def _problem_response(
    request: Request,
    status: int,
    code: str,
    title: str,
    detail: str,
    *,
    headers: Mapping[str, str] | None = None,
    errors: list[JsonObject] | None = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "unknown")
    body: JsonObject = {
        "type": f"https://local.invalid/problems/{code}",
        "title": title,
        "status": status,
        "detail": detail,
        "instance": str(request.url.path),
        "code": code,
        "request_id": request_id,
    }
    if errors is not None:
        body["errors"] = errors
    response_headers = dict(headers or {})
    response_headers["X-Request-ID"] = request_id
    return JSONResponse(
        body,
        status_code=status,
        headers=response_headers,
        media_type="application/problem+json",
    )


def create_app(
    runtime: ReliableMultiAgentRuntime,
    config: ApiAdapterConfig,
) -> FastAPI:
    """Create one local API app without reading secrets from global config."""

    config.validate()
    if config.job_database_path.resolve() == runtime.store.database_path.resolve():
        raise ValueError("API job state must be separate from runtime event state")
    store = SQLiteApiJobStore(config.job_database_path)
    queue = AsyncWorkflowQueue(
        runtime,
        store,
        worker_count=config.worker_count,
        queue_capacity=config.queue_capacity,
        shutdown_timeout_seconds=config.shutdown_timeout_seconds,
    )
    metrics = MetricRegistry()
    metrics.set_gauge("reliable_runtime_api_workers", queue.worker_count)
    metrics.set_gauge("reliable_runtime_api_queue_capacity", queue.queue.maxsize)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.api_job_store = store
        app.state.async_workflow_queue = queue
        await queue.start()
        try:
            yield
        finally:
            await queue.stop()

    app = FastAPI(
        title="Reliable Multi-Agent Runtime API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.runtime = runtime
    app.state.api_job_store = store
    app.state.async_workflow_queue = queue
    app.state.metrics = metrics
    api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next: Any):
        started = time.perf_counter()
        supplied = request.headers.get("X-Request-ID", "").strip()
        request_id = (
            supplied
            if supplied and len(supplied) <= 128
            else "req_" + uuid.uuid4().hex
        )
        request.state.request_id = request_id
        try:
            response = await call_next(request)
        except Exception:
            metrics.increment("reliable_runtime_http_requests_total")
            metrics.increment("reliable_runtime_http_server_errors_total")
            metrics.observe(
                "reliable_runtime_http_request_duration_seconds",
                time.perf_counter() - started,
            )
            raise
        metrics.increment("reliable_runtime_http_requests_total")
        if response.status_code >= 500:
            metrics.increment("reliable_runtime_http_server_errors_total")
        metrics.observe(
            "reliable_runtime_http_request_duration_seconds",
            time.perf_counter() - started,
        )
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(ApiProblem)
    async def handle_api_problem(request: Request, exc: ApiProblem):
        return _problem_response(
            request,
            exc.status,
            exc.code,
            exc.title,
            exc.detail,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError):
        errors = [
            {
                "location": [str(item) for item in error["loc"]],
                "message": error["msg"],
                "type": error["type"],
            }
            for error in exc.errors()
        ]
        return _problem_response(
            request,
            422,
            "request_validation_failed",
            "Request validation failed",
            "one or more request fields are invalid",
            errors=errors,
        )

    async def require_api_key(
        x_api_key: str | None = Security(api_key_header),
    ) -> None:
        if x_api_key is None or not secrets.compare_digest(
            x_api_key, config.api_key
        ):
            raise ApiProblem(
                401,
                "authentication_required",
                "Authentication required",
                "a valid X-API-Key header is required",
                headers={"WWW-Authenticate": "ApiKey"},
            )

    protected = [Depends(require_api_key)]

    @app.get("/healthz")
    async def health() -> JsonObject:
        return {"status": "alive"}

    @app.get("/readyz")
    async def ready() -> JSONResponse:
        status = 200 if queue.accepting else 503
        return JSONResponse(
            {
                "status": "ready" if queue.accepting else "not_ready",
                "accepting": queue.accepting,
                "queue_depth": queue.queue.qsize(),
                "queue_capacity": queue.queue.maxsize,
                "worker_count": queue.worker_count,
                "active_jobs": queue.active_jobs,
                "peak_active_jobs": queue.peak_active_jobs,
            },
            status_code=status,
        )

    @app.get("/metrics", response_class=PlainTextResponse)
    async def prometheus_metrics() -> PlainTextResponse:
        metrics.set_gauge(
            "reliable_runtime_api_accepting",
            1 if queue.accepting else 0,
        )
        metrics.set_gauge(
            "reliable_runtime_api_queue_depth",
            queue.queue.qsize(),
        )
        metrics.set_gauge(
            "reliable_runtime_api_active_jobs",
            queue.active_jobs,
        )
        metrics.set_gauge(
            "reliable_runtime_api_peak_active_jobs",
            queue.peak_active_jobs,
        )
        return PlainTextResponse(
            metrics.render_prometheus(),
            media_type="text/plain; version=0.0.4",
        )

    @app.get("/v1/openapi.json", dependencies=protected)
    async def openapi_schema() -> JsonObject:
        return dict(app.openapi())

    @app.post("/v1/workflows", status_code=202, dependencies=protected)
    async def submit_workflow(
        payload: WorkflowSubmission,
        request: Request,
        idempotency_key: Annotated[
            str | None, Header(alias="Idempotency-Key")
        ] = None,
    ) -> JSONResponse:
        if (
            idempotency_key is None
            or not (8 <= len(idempotency_key) <= 128)
            or re.fullmatch(r"[A-Za-z0-9._:-]+", idempotency_key) is None
        ):
            raise ApiProblem(
                400,
                "invalid_idempotency_key",
                "Invalid idempotency key",
                "Idempotency-Key must contain 8 to 128 characters",
            )
        try:
            job, replayed = await queue.submit(
                idempotency_key, payload.model_dump(mode="json")
            )
        except ApiIdempotencyConflict as exc:
            raise ApiProblem(
                409,
                "idempotency_conflict",
                "Idempotency conflict",
                str(exc),
            ) from exc
        except ApiTaskConflict as exc:
            raise ApiProblem(
                409,
                "task_conflict",
                "Task conflict",
                str(exc),
            ) from exc
        except ApiQueueOverloaded as exc:
            response = _problem_response(
                request,
                429,
                "queue_overloaded",
                "Queue overloaded",
                "the bounded async queue is full; retry with a new task",
                headers={"Retry-After": "1", "Location": f"/v1/jobs/{exc.job.job_id}"},
            )
            return response
        body = job.to_dict()
        body["idempotency_replayed"] = replayed
        return JSONResponse(
            body,
            status_code=202,
            headers={
                "Location": f"/v1/jobs/{job.job_id}",
                "X-Request-ID": request.state.request_id,
            },
        )

    @app.get("/v1/jobs/{job_id}", dependencies=protected)
    async def get_job(job_id: str) -> JsonObject:
        try:
            job = await asyncio.to_thread(store.get, job_id)
        except ApiJobNotFound as exc:
            raise ApiProblem(
                404,
                "job_not_found",
                "Job not found",
                "the requested job does not exist",
            ) from exc
        return job.to_dict()

    @app.post("/v1/jobs/{job_id}/cancel", dependencies=protected)
    async def cancel_job(job_id: str) -> JsonObject:
        try:
            job = await queue.cancel(job_id)
        except ApiJobNotFound as exc:
            raise ApiProblem(
                404,
                "job_not_found",
                "Job not found",
                "the requested job does not exist",
            ) from exc
        return job.to_dict()

    return app


__all__ = [
    "ApiAdapterConfig",
    "ApiJobStatus",
    "AsyncWorkflowQueue",
    "SQLiteApiJobStore",
    "WorkflowSubmission",
    "create_app",
]
