from __future__ import annotations

from typing import Any

from .career_store import CareerRepository
from .learning_models import semantic_fingerprint
from .learning_plan import LearningPlanService


class LearningContextPacketBuilder:
    """Token-bounded learning projection for Codex and local model adapters."""

    def __init__(self, career_repository: CareerRepository) -> None:
        self.service = LearningPlanService(career_repository)
        self.repository = self.service.repository

    @staticmethod
    def _semantic_gap(payload: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in payload.items() if key != "created_at"}

    @staticmethod
    def _semantic_task(payload: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value
            for key, value in payload.items()
            if key not in {"created_at", "updated_at", "completed_at"}
        }

    @staticmethod
    def _semantic_attempt(payload: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in payload.items() if key != "created_at"}

    def build_brief(
        self,
        plan_id: str,
        *,
        known_fingerprint: str = "",
        known_section_fingerprints: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        plan = self.repository.get_plan(plan_id)
        if plan is None:
            raise ValueError("学习计划不存在")
        freshness = self.service.freshness(plan.plan_id)
        gaps = self.repository.list_gaps(plan.plan_id)
        tasks = self.repository.list_tasks(plan.plan_id)
        attempts = self.repository.list_attempts(plan_id=plan.plan_id)

        plan_semantic = {
            "planId": plan.plan_id,
            "profileId": plan.profile_id,
            "opportunityId": plan.opportunity_id,
            "status": plan.status,
            "revision": plan.revision,
            "inputFingerprint": plan.input_fingerprint,
            "policyVersion": plan.policy_version,
            "weeklyMinutes": plan.weekly_minutes,
            "durationDays": plan.duration_days,
            "freshness": {
                "state": freshness["state"],
                "currentFingerprint": freshness["currentFingerprint"],
            },
        }
        gap_semantics = [self._semantic_gap(item.to_dict()) for item in gaps]
        task_semantics = [self._semantic_task(item.to_dict()) for item in tasks]
        attempt_semantics = [
            self._semantic_attempt(item.to_dict()) for item in attempts
        ]
        section_fingerprints = {
            "plan": semantic_fingerprint(plan_semantic),
            "gaps": semantic_fingerprint(gap_semantics),
            "tasks": semantic_fingerprint(task_semantics),
            "attempts": semantic_fingerprint(attempt_semantics),
        }
        context_fingerprint = semantic_fingerprint(section_fingerprints)
        base = {
            "contractVersion": "1.0",
            "planId": plan.plan_id,
            "fingerprint": context_fingerprint,
            "sectionFingerprints": section_fingerprints,
            "notModified": bool(
                known_fingerprint.strip()
                and known_fingerprint.strip() == context_fingerprint
            ),
        }
        if base["notModified"]:
            return {**base, "changedSections": []}

        known_sections = known_section_fingerprints or {}
        changed_sections = [
            name
            for name, fingerprint in section_fingerprints.items()
            if known_sections.get(name) != fingerprint
        ]
        learnable = [item for item in gaps if item.gap_type != "constraint"]
        constraints = [item for item in gaps if item.gap_type == "constraint"]
        top_gaps = learnable[:8]
        active_tasks = [
            item
            for item in tasks
            if item.status in {"draft", "active", "evidence_ready"}
        ][:12]
        return {
            **base,
            "changedSections": changed_sections,
            "summary": {
                "status": plan.status,
                "revision": plan.revision,
                "freshness": freshness["state"],
                "weeklyMinutes": plan.weekly_minutes,
                "durationDays": plan.duration_days,
                "gapCount": len(learnable),
                "constraintCount": len(constraints),
                "taskCount": len(tasks),
                "attemptCount": len(attempts),
            },
            "topGaps": [
                {
                    "gapId": item.gap_id,
                    "canonicalName": item.canonical_name[:160],
                    "gapType": item.gap_type,
                    "coverageState": item.coverage_state,
                    "priorityScore": item.priority_score,
                    "learnability": item.learnability,
                    "requirementRefCount": len(item.requirement_refs),
                    "evaluationRefCount": len(item.evaluation_refs),
                }
                for item in top_gaps
            ],
            "activeTasks": [
                {
                    "taskId": item.task_id,
                    "gapId": item.gap_id,
                    "taskType": item.task_type,
                    "status": item.status,
                    "title": item.title[:300],
                    "estimatedMinutes": item.estimated_minutes,
                    "revision": item.revision,
                }
                for item in active_tasks
            ],
            "omittedCounts": {
                "gaps": max(0, len(learnable) - len(top_gaps)),
                "tasks": max(0, len([item for item in tasks if item.status in {"draft", "active", "evidence_ready"}]) - len(active_tasks)),
            },
            "availableDetailKinds": ["gap", "task", "attempt"],
            "safeProjection": {
                "rawJobDescriptionIncluded": False,
                "fullInterviewAnswersIncluded": False,
                "hiddenRubricIncluded": False,
                "privateCandidateSourcesIncluded": False,
                "liveExternalWritesEnabled": False,
            },
        }

    def get_detail(
        self,
        *,
        plan_id: str,
        kind: str,
        entity_id: str,
    ) -> dict[str, Any]:
        plan = self.repository.get_plan(plan_id)
        if plan is None:
            raise ValueError("学习计划不存在")
        normalized_kind = kind.strip()
        if normalized_kind == "gap":
            gap = self.repository.get_gap(entity_id)
            if gap is None or gap.plan_id != plan.plan_id:
                raise ValueError("学习缺口不属于当前计划")
            payload = gap.to_dict()
        elif normalized_kind == "task":
            task = self.repository.get_task(entity_id)
            if task is None or task.plan_id != plan.plan_id:
                raise ValueError("学习任务不属于当前计划")
            payload = task.to_dict()
        elif normalized_kind == "attempt":
            attempts = {
                item.attempt_id: item
                for item in self.repository.list_attempts(plan_id=plan.plan_id)
            }
            attempt = attempts.get(entity_id.strip())
            if attempt is None:
                raise ValueError("学习尝试不属于当前计划")
            payload = attempt.to_dict()
        else:
            raise ValueError("学习详情类型必须是gap、task或attempt")
        return {
            "planId": plan.plan_id,
            "kind": normalized_kind,
            "entity": payload,
            "rawSourceTextIncluded": False,
            "liveExternalWritesEnabled": False,
        }
