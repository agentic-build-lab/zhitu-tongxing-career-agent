"""Role-specific capability boundaries backed by a deterministic fake provider."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping

from .contracts import (
    AgentMessage,
    AgentRole,
    PlanStep,
    ResearchFinding,
    ReviewDecision,
    ToolCall,
    WorkflowState,
    stable_hash,
)
from .errors import ResearchCancelled
from .provider_resilience import ProviderResilienceGuard
from .tools import LocalToolRegistry, ToolSpec


def _stable_identifier(prefix: str, value: Any) -> str:
    return f"{prefix}_{stable_hash(value)[:20]}"


class CancellationToken:
    """Thread-safe cooperative cancellation for local read-only branches."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason = "cancelled_by_caller"

    def cancel(self, reason: str = "cancelled_by_caller") -> None:
        self._reason = reason
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise ResearchCancelled(self._reason)


class DeterministicFakeProvider:
    """Local provider substitute with deterministic fixtures and injectable delay."""

    DEFAULT_KNOWLEDGE: dict[str, dict[str, tuple[str, ...]]] = {
        "event_sourcing": {
            "facts": (
                "Events are append-only inputs to a pure reducer.",
                "Checkpoint state can be compared with a replayed state.",
            ),
            "citations": ("local_fixture://event_sourcing/v1",),
        },
        "idempotency": {
            "facts": (
                "A task-scoped idempotency key identifies one logical effect.",
                "Payload mismatch under the same key must be rejected.",
            ),
            "citations": ("local_fixture://idempotency/v1",),
        },
        "human_approval": {
            "facts": (
                "Approval is bound to an exact state revision and tool payload.",
                "An unrelated state transition makes the old approval stale.",
            ),
            "citations": ("local_fixture://human_approval/v1",),
        },
    }

    def __init__(
        self,
        knowledge: Mapping[str, Mapping[str, tuple[str, ...]]] | None = None,
        delays_seconds: Mapping[str, float] | None = None,
    ) -> None:
        source = knowledge or self.DEFAULT_KNOWLEDGE
        self._knowledge = {
            key: {
                "facts": tuple(value.get("facts", ())),
                "citations": tuple(value.get("citations", ())),
            }
            for key, value in source.items()
        }
        self._delays_seconds = dict(delays_seconds or {})

    def lookup(self, query: str, token: CancellationToken) -> dict[str, tuple[str, ...]]:
        delay = max(0.0, float(self._delays_seconds.get(query, 0.0)))
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline:
            token.raise_if_cancelled()
            time.sleep(min(0.005, max(0.0, deadline - time.monotonic())))
        token.raise_if_cancelled()
        fixture = self._knowledge.get(query)
        if fixture is None:
            return {
                "facts": (f"No local fixture matched query: {query}",),
                "citations": ("local_fixture://no_match/v1",),
            }
        return fixture


@dataclass(frozen=True, slots=True)
class PlannerOutput:
    steps: tuple[PlanStep, ...]
    message: AgentMessage


class PlannerCapability:
    """May decompose goals; cannot research, run tools, approve, or review."""

    def build_plan(
        self, task_id: str, goal: str, logical_sequence: int
    ) -> PlannerOutput:
        steps = (
            PlanStep(
                step_id="collect_local_evidence",
                owner=AgentRole.RESEARCHER,
                objective=f"Collect deterministic local evidence for: {goal}",
                completion_signal="at_least_one_cited_finding",
            ),
            PlanStep(
                step_id="execute_bounded_action",
                owner=AgentRole.EXECUTOR,
                objective="Execute one allow-listed local action with an idempotency key.",
                completion_signal="one_persisted_tool_result",
            ),
            PlanStep(
                step_id="review_artifacts",
                owner=AgentRole.REVIEWER,
                objective="Check plan, evidence, and execution artifacts.",
                completion_signal="explicit_review_decision",
            ),
        )
        message = AgentMessage(
            message_id=_stable_identifier(
                "msg",
                {
                    "task_id": task_id,
                    "role": AgentRole.PLANNER.value,
                    "revision": logical_sequence,
                    "goal": goal,
                },
            ),
            role=AgentRole.PLANNER,
            capability="goal_decomposition",
            kind="plan",
            payload={"step_ids": [step.step_id for step in steps]},
            read_only=True,
            logical_sequence=logical_sequence,
        )
        return PlannerOutput(steps=steps, message=message)


@dataclass(frozen=True, slots=True)
class ResearchOutput:
    finding: ResearchFinding
    message: AgentMessage


class ResearcherCapability:
    """May read the local provider; cannot mutate workflow or invoke tools."""

    def __init__(
        self,
        provider: DeterministicFakeProvider,
        resilience_guard: ProviderResilienceGuard | None = None,
    ) -> None:
        self._provider = provider
        self._resilience_guard = resilience_guard

    def research(
        self,
        task_id: str,
        branch_id: str,
        query: str,
        logical_sequence: int,
        token: CancellationToken,
        timeout_seconds: float | None = None,
    ) -> ResearchOutput:
        if self._resilience_guard is None:
            fixture = self._provider.lookup(query, token)
        else:
            fixture = self._resilience_guard.call(
                lambda: self._provider.lookup(query, token),
                deadline_seconds=timeout_seconds,
                cancellation_token=token,
            )
        finding = ResearchFinding(
            branch_id=branch_id,
            query=query,
            facts=tuple(fixture["facts"]),
            citations=tuple(fixture["citations"]),
        )
        message = AgentMessage(
            message_id=_stable_identifier(
                "msg",
                {
                    "task_id": task_id,
                    "role": AgentRole.RESEARCHER.value,
                    "branch_id": branch_id,
                    "query": query,
                    "revision": logical_sequence,
                },
            ),
            role=AgentRole.RESEARCHER,
            capability="local_fixture_research",
            kind="research_finding",
            payload={
                "branch_id": branch_id,
                "query": query,
                "fact_count": len(finding.facts),
                "citations": list(finding.citations),
            },
            read_only=True,
            logical_sequence=logical_sequence,
        )
        return ResearchOutput(finding=finding, message=message)


class ExecutorCapability:
    """May prepare and execute allow-listed tools; cannot approve its own calls."""

    def __init__(self, registry: LocalToolRegistry) -> None:
        self._registry = registry

    def prepare_call(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
        idempotency_key: str,
    ) -> tuple[ToolCall, ToolSpec]:
        call = self._registry.prepare_call(tool_name, arguments, idempotency_key)
        return call, self._registry.get_spec(tool_name)

    @property
    def registry(self) -> LocalToolRegistry:
        return self._registry


@dataclass(frozen=True, slots=True)
class ReviewerOutput:
    decision: ReviewDecision
    message: AgentMessage


class ReviewerCapability:
    """May inspect immutable artifacts; cannot alter or execute them."""

    def review(self, state: WorkflowState, logical_sequence: int) -> ReviewerOutput:
        reasons: list[str] = []
        if not state.plan:
            reasons.append("missing_plan")
        if not state.findings:
            reasons.append("missing_research_evidence")
        if not state.executions:
            reasons.append("missing_tool_execution")
        accepted = not reasons
        if accepted:
            reasons.append("required_local_artifacts_present")
        decision = ReviewDecision(
            accepted=accepted,
            reasons=tuple(reasons),
            checked_execution_ids=tuple(
                execution.execution_id for execution in state.executions
            ),
        )
        message = AgentMessage(
            message_id=_stable_identifier(
                "msg",
                {
                    "task_id": state.task_id,
                    "role": AgentRole.REVIEWER.value,
                    "revision": logical_sequence,
                    "decision": decision.to_dict(),
                },
            ),
            role=AgentRole.REVIEWER,
            capability="artifact_review",
            kind="review_decision",
            payload=decision.to_dict(),
            read_only=True,
            logical_sequence=logical_sequence,
        )
        return ReviewerOutput(decision=decision, message=message)
