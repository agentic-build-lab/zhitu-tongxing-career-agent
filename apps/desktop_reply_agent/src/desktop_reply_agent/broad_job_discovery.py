from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from .boss_job_adapter import BossJobAdapter, BossLoginRequired, BossVerificationRequired
from .career_search_plan import build_broad_search_plan
from .career_store import CareerRepository
from .job_import_service import JobImportService
from .job_source_adapter import JobDiscoveryRequest


DISCOVERY_CURSOR_KEY = "boss_broad_discovery_task_index"
DISCOVERY_CYCLE_KEY = "boss_broad_discovery_cycle"
DISCOVERY_TASK_RESULT_PREFIX = "boss_broad_discovery_task_result"
DISCOVERY_CYCLE_PLAN_PREFIX = "boss_broad_discovery_cycle_plan"
DISCOVERY_CYCLE_SUPERSESSION_PREFIX = "boss_broad_discovery_cycle_supersession"
DISCOVERY_MANUAL_PAUSE_KEY = "boss_broad_discovery_manual_pause"


class BroadDiscoveryManualActionRequired(RuntimeError):
    pass


def discovery_task_result_key(cycle: int, task_id: str) -> str:
    """Build the durable result key for one logical search task and cycle."""
    normalized_task_id = task_id.strip()
    if not normalized_task_id:
        raise ValueError("搜索任务标识不能为空")
    return f"{DISCOVERY_TASK_RESULT_PREFIX}:{max(0, int(cycle))}:{normalized_task_id}"


def discovery_cycle_plan_key(cycle: int) -> str:
    return f"{DISCOVERY_CYCLE_PLAN_PREFIX}:{max(0, int(cycle))}"


@dataclass(frozen=True, slots=True)
class BroadDiscoveryDirectionCoverage:
    direction_id: str
    direction: str
    task_count: int
    completed_task_count: int
    detected_result_count: int
    zero_result_task_count: int
    completion_percent: int


@dataclass(frozen=True, slots=True)
class BroadDiscoveryPlanStatus:
    plan_id: str
    plan_schema_version: int
    cycle: int
    task_count: int
    completed_task_count: int
    remaining_task_count: int
    detected_result_count: int
    zero_result_task_count: int
    completion_percent: int
    next_task_index: int
    completed: bool
    legacy_unbound_cursor: int
    direction_coverage: tuple[BroadDiscoveryDirectionCoverage, ...]


@dataclass(frozen=True, slots=True)
class BroadDiscoveryStepResult:
    task_index: int
    task_count: int
    direction: str
    keyword: str
    city: str
    detected: int
    created: int
    updated: int
    skipped: int
    completed: bool = False
    plan_id: str = ""
    task_id: str = ""
    cycle: int = 0
    completed_task_count: int = 0
    remaining_task_count: int = 0
    completion_percent: int = 0


class BroadJobDiscoveryService:
    """Run one BOSS search task with recoverable, auditable progress."""

    def __init__(
        self,
        repository: CareerRepository,
        adapter: BossJobAdapter,
    ) -> None:
        self.repository = repository
        self.adapter = adapter
        self.import_service = JobImportService(repository)

    def inspect_plan(self) -> BroadDiscoveryPlanStatus:
        """Return coverage offline; the first read atomically binds the cycle plan."""
        cycle = self.repository.load_integration_cursor(DISCOVERY_CYCLE_KEY)
        plan = self._plan_for_cycle(cycle)
        return self._inspect_plan(plan)

    def manual_pause_status(self) -> dict[str, Any] | None:
        return self.repository.load_integration_state(DISCOVERY_MANUAL_PAUSE_KEY)

    def record_manual_pause(self, error: Exception) -> bool:
        if not isinstance(error, (BossVerificationRequired, BossLoginRequired)):
            return False
        reason_type = (
            "verification_required"
            if isinstance(error, BossVerificationRequired)
            else "login_required"
        )
        self.repository.save_integration_state(
            DISCOVERY_MANUAL_PAUSE_KEY,
            {
                "reasonType": reason_type,
                "message": str(error)[:1000],
                "pausedAt": datetime.now(timezone.utc).isoformat(),
            },
        )
        return True

    def clear_manual_pause(self) -> bool:
        deleted = self.repository.delete_integration_state(
            DISCOVERY_MANUAL_PAUSE_KEY
        )
        cycle = self.repository.load_integration_cursor(DISCOVERY_CYCLE_KEY)
        self.repository.release_discovery_task_cooldowns(cycle)
        return deleted

    def start_new_cycle(self) -> BroadDiscoveryPlanStatus:
        """Start a fresh pass only after every task in the current pass completed."""
        status = self.inspect_plan()
        if not status.completed:
            raise ValueError(
                "当前搜索周期尚未完成，不能跳过剩余任务开启新周期"
            )
        self.repository.save_integration_cursor(
            DISCOVERY_CYCLE_KEY,
            status.cycle + 1,
        )
        return self.inspect_plan()

    def refresh_plan_after_policy_change(
        self,
        *,
        reason: str,
    ) -> BroadDiscoveryPlanStatus:
        """Supersede an unfinished legacy plan without erasing its audit trail."""

        normalized_reason = reason.strip()
        if not normalized_reason:
            raise ValueError("搜索策略更新原因不能为空")
        current = self.inspect_plan()
        proposed = build_broad_search_plan(
            self.repository.load_profile(),
            limit=100,
        )
        proposed_schema = int(proposed["planSchemaVersion"])
        if current.plan_schema_version >= proposed_schema:
            return current

        next_cycle = current.cycle + 1
        while True:
            existing = self.repository.load_integration_state(
                discovery_cycle_plan_key(next_cycle)
            )
            if existing is None:
                state = self.repository.create_integration_state_if_absent(
                    discovery_cycle_plan_key(next_cycle),
                    {"cycle": next_cycle, "plan": proposed},
                )
                plan = state.get("plan")
                if not isinstance(plan, dict):
                    raise RuntimeError("新搜索周期计划格式无效")
                self._validate_stored_plan(plan)
                break
            plan = existing.get("plan")
            if (
                isinstance(plan, dict)
                and int(plan.get("planSchemaVersion", 0)) >= proposed_schema
            ):
                self._validate_stored_plan(plan)
                break
            next_cycle += 1

        self.repository.save_integration_state(
            f"{DISCOVERY_CYCLE_SUPERSESSION_PREFIX}:{current.cycle}",
            {
                "fromCycle": current.cycle,
                "fromPlanId": current.plan_id,
                "fromPlanSchemaVersion": current.plan_schema_version,
                "fromCompletedTaskCount": current.completed_task_count,
                "fromRemainingTaskCount": current.remaining_task_count,
                "toCycle": next_cycle,
                "toPlanId": str(plan["planId"]),
                "toPlanSchemaVersion": int(plan["planSchemaVersion"]),
                "reason": normalized_reason,
                "supersededAt": datetime.now(timezone.utc).isoformat(),
            },
        )
        self.repository.save_integration_cursor(DISCOVERY_CYCLE_KEY, next_cycle)
        return self.inspect_plan()

    def _plan_for_cycle(self, cycle: int) -> dict[str, Any]:
        proposed_plan = build_broad_search_plan(
            self.repository.load_profile(),
            limit=100,
        )
        state = self.repository.create_integration_state_if_absent(
            discovery_cycle_plan_key(cycle),
            {"cycle": cycle, "plan": proposed_plan},
        )
        if int(state.get("cycle", -1)) != cycle:
            raise RuntimeError("搜索周期计划绑定损坏，已停止自动探索")
        plan = state.get("plan")
        if not isinstance(plan, dict):
            raise RuntimeError("搜索周期计划格式无效，已停止自动探索")
        self._validate_stored_plan(plan)
        return plan

    @staticmethod
    def _validate_stored_plan(plan: dict[str, Any]) -> None:
        plan_id = str(plan.get("planId", "")).strip()
        tasks = plan.get("tasks")
        if not plan_id.startswith("boss_broad_v") or not isinstance(tasks, list):
            raise RuntimeError("搜索周期计划身份无效，已停止自动探索")
        seen_task_ids: set[str] = set()
        for task in tasks:
            if not isinstance(task, dict):
                raise RuntimeError("搜索周期任务格式无效，已停止自动探索")
            task_id = str(task.get("taskId", "")).strip()
            search_url = str(task.get("searchUrl", "")).strip()
            parsed = urlparse(search_url)
            if (
                not task_id.startswith("boss_task_v")
                or task_id in seen_task_ids
                or parsed.scheme != "https"
                or parsed.hostname != "www.zhipin.com"
                or parsed.path.casefold() != "/web/geek/jobs"
            ):
                raise RuntimeError("搜索周期任务身份或地址无效，已停止自动探索")
            for field_name in ("directionId", "direction", "keyword", "city"):
                if not str(task.get(field_name, "")).strip():
                    raise RuntimeError("搜索周期任务字段缺失，已停止自动探索")
            seen_task_ids.add(task_id)

    def _inspect_plan(self, plan: dict[str, Any]) -> BroadDiscoveryPlanStatus:
        tasks = list(plan["tasks"])
        cycle = self.repository.load_integration_cursor(DISCOVERY_CYCLE_KEY)
        result_markers = [
            self.repository.load_integration_cursor(
                discovery_task_result_key(cycle, str(task["taskId"]))
            )
            for task in tasks
        ]
        completed_task_count = sum(marker > 0 for marker in result_markers)
        detected_result_count = sum(max(0, marker - 1) for marker in result_markers)
        zero_result_task_count = sum(marker == 1 for marker in result_markers)
        task_count = len(tasks)
        completed = completed_task_count == task_count
        next_task_index = next(
            (index for index, marker in enumerate(result_markers) if marker == 0),
            task_count,
        )

        direction_buckets: dict[str, dict[str, object]] = {}
        for task, marker in zip(tasks, result_markers, strict=True):
            direction_id = str(task["directionId"])
            bucket = direction_buckets.setdefault(
                direction_id,
                {
                    "direction": str(task["direction"]),
                    "task_count": 0,
                    "completed_task_count": 0,
                    "detected_result_count": 0,
                    "zero_result_task_count": 0,
                },
            )
            bucket["task_count"] = int(bucket["task_count"]) + 1
            if marker > 0:
                bucket["completed_task_count"] = (
                    int(bucket["completed_task_count"]) + 1
                )
                bucket["detected_result_count"] = (
                    int(bucket["detected_result_count"]) + marker - 1
                )
                if marker == 1:
                    bucket["zero_result_task_count"] = (
                        int(bucket["zero_result_task_count"]) + 1
                    )

        direction_coverage = tuple(
            BroadDiscoveryDirectionCoverage(
                direction_id=direction_id,
                direction=str(bucket["direction"]),
                task_count=int(bucket["task_count"]),
                completed_task_count=int(bucket["completed_task_count"]),
                detected_result_count=int(bucket["detected_result_count"]),
                zero_result_task_count=int(bucket["zero_result_task_count"]),
                completion_percent=round(
                    int(bucket["completed_task_count"])
                    / int(bucket["task_count"])
                    * 100
                ),
            )
            for direction_id, bucket in direction_buckets.items()
        )
        return BroadDiscoveryPlanStatus(
            plan_id=str(plan["planId"]),
            plan_schema_version=int(plan["planSchemaVersion"]),
            cycle=cycle,
            task_count=task_count,
            completed_task_count=completed_task_count,
            remaining_task_count=task_count - completed_task_count,
            detected_result_count=detected_result_count,
            zero_result_task_count=zero_result_task_count,
            completion_percent=(
                round(completed_task_count / task_count * 100) if task_count else 100
            ),
            next_task_index=next_task_index,
            completed=completed,
            legacy_unbound_cursor=self.repository.load_integration_cursor(
                DISCOVERY_CURSOR_KEY
            ),
            direction_coverage=direction_coverage,
        )

    def execute_next(
        self,
        *,
        maximum_results: int = 100,
        headless: bool = True,
    ) -> BroadDiscoveryStepResult:
        pause_state = self.manual_pause_status()
        if pause_state is not None:
            message = str(pause_state.get("message", "")).strip()
            raise BroadDiscoveryManualActionRequired(
                message or "自动探索等待人工完成登录或安全验证"
            )
        cycle = self.repository.load_integration_cursor(DISCOVERY_CYCLE_KEY)
        plan = self._plan_for_cycle(cycle)
        tasks = list(plan["tasks"])
        status = self._inspect_plan(plan)
        task_count = status.task_count
        task_index = status.next_task_index
        if status.completed:
            return BroadDiscoveryStepResult(
                task_index=task_index,
                task_count=task_count,
                direction="",
                keyword="",
                city="",
                detected=0,
                created=0,
                updated=0,
                skipped=0,
                completed=True,
                plan_id=status.plan_id,
                cycle=status.cycle,
                completed_task_count=status.completed_task_count,
                remaining_task_count=status.remaining_task_count,
                completion_percent=status.completion_percent,
            )
        task = tasks[task_index]
        task_id = str(task["taskId"])
        request = JobDiscoveryRequest(
            url=str(task["searchUrl"]),
            adapter_id=self.adapter.adapter_id,
            headless=headless,
            maximum_results=max(1, min(maximum_results, 100)),
        )
        claim_token = self.repository.claim_discovery_task(status.cycle, task_id)
        try:
            listings = self.adapter.discover(request)
            imported = self.import_service.import_listings(
                listings,
                search_direction_id=str(task["directionId"]),
                search_direction=str(task["direction"]),
                discovery_keyword=str(task["keyword"]),
                discovery_task_id=task_id,
            )
        except Exception as exc:
            self.record_manual_pause(exc)
            self.repository.cooldown_discovery_task(
                status.cycle,
                task_id,
                claim_token,
                error=str(exc),
            )
            raise
        # Completion and the detected+1 marker are committed atomically, so a
        # legitimate zero result is distinct from a crash or unfinished task.
        self.repository.complete_discovery_task(
            status.cycle,
            task_id,
            claim_token,
            detected_result_count=len(listings),
            result_cursor_key=discovery_task_result_key(status.cycle, task_id),
        )
        updated_status = self._inspect_plan(plan)
        return BroadDiscoveryStepResult(
            task_index=task_index,
            task_count=task_count,
            direction=str(task["direction"]),
            keyword=str(task["keyword"]),
            city=str(task["city"]),
            detected=len(listings),
            created=imported.created,
            updated=imported.updated,
            skipped=imported.skipped,
            completed=updated_status.completed,
            plan_id=updated_status.plan_id,
            task_id=task_id,
            cycle=updated_status.cycle,
            completed_task_count=updated_status.completed_task_count,
            remaining_task_count=updated_status.remaining_task_count,
            completion_percent=updated_status.completion_percent,
        )
