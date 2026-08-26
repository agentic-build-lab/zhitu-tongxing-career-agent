from __future__ import annotations

from .career_search_plan import direction_scope_id, search_direction_by_id
from .career_store import CareerRepository
from .learning_plan import LearningPlanService


class CandidateLearningPlanRefreshService:
    """Keep reviewable system learning plans current after new HR requirements."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository
        self.learning = LearningPlanService(repository)

    def refresh_for_opportunity(self, opportunity_id: str) -> dict[str, object]:
        opportunity = self.repository.get_opportunity(opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在，无法刷新学习计划")
        scopes = [
            direction_scope_id(direction_id)
            for direction_id in opportunity.search_direction_ids
            if search_direction_by_id(direction_id) is not None
        ]
        if not scopes:
            scopes = [opportunity.opportunity_id]
        existing = self.learning.repository.list_plans("primary")
        created: list[str] = []
        current: list[str] = []
        for scope in dict.fromkeys(scopes):
            latest = next(
                (plan for plan in existing if plan.opportunity_id == scope),
                None,
            )
            if latest is not None and self.learning.freshness(
                latest.plan_id
            )["current"]:
                current.append(latest.plan_id)
                continue
            payload = self.learning.create_plan(
                profile_id="primary",
                opportunity_id=scope,
                weekly_minutes=(
                    latest.weekly_minutes if latest is not None else 300
                ),
                duration_days=(
                    latest.duration_days if latest is not None else 14
                ),
                created_by="system",
            )
            created.append(str(payload["plan"]["plan_id"]))
        return {
            "opportunityId": opportunity.opportunity_id,
            "scopes": list(dict.fromkeys(scopes)),
            "createdPlanIds": created,
            "currentPlanIds": current,
        }
