from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

from .candidate_automation_store import CandidateAutomationStore
from .candidate_conversion_attribution import CandidateConversionAttributionService
from .career_models import ApplicationStatus
from .career_search_plan import (
    AUTOMATION_SEARCH_DIRECTIONS,
    opportunity_matches_direction,
)
from .career_store import CareerRepository


PROGRESSED_STATUSES = frozenset(
    {
        ApplicationStatus.APPLIED,
        ApplicationStatus.HR_CHAT,
        ApplicationStatus.WRITTEN_TEST,
        ApplicationStatus.INTERVIEW,
        ApplicationStatus.OFFER,
        ApplicationStatus.REJECTED,
    }
)


def _percent(numerator: int, denominator: int) -> int:
    return round(numerator / denominator * 100) if denominator else 0


class CandidateAutomationAnalyticsService:
    """Deterministic conversion dashboard derived only from local career facts."""

    def __init__(
        self,
        repository: CareerRepository,
        store: CandidateAutomationStore,
    ) -> None:
        self.repository = repository
        self.store = store

    def snapshot(self, *, record: bool = False) -> dict[str, object]:
        opportunities = self.repository.list_opportunities()
        status_counts = Counter(item.status.value for item in opportunities)
        events_by_opportunity = {
            item.opportunity_id: self.repository.list_events(item.opportunity_id)
            for item in opportunities
        }
        event_counts = Counter(
            event.event_type
            for events in events_by_opportunity.values()
            for event in events
        )
        runtime = self.store.runtime_status()
        direction_metrics: list[dict[str, object]] = []
        recommendations: list[str] = []
        for direction in AUTOMATION_SEARCH_DIRECTIONS:
            scoped = [
                item
                for item in opportunities
                if opportunity_matches_direction(item, direction.direction_id)
            ]
            if not scoped:
                continue
            applied = sum(
                item.status in PROGRESSED_STATUSES
                or any(
                    event.event_type == "application_submitted"
                    for event in events_by_opportunity[item.opportunity_id]
                )
                for item in scoped
            )
            hr_responses = sum(
                item.status
                in {
                    ApplicationStatus.HR_CHAT,
                    ApplicationStatus.WRITTEN_TEST,
                    ApplicationStatus.INTERVIEW,
                    ApplicationStatus.OFFER,
                }
                or any(
                    event.event_type == "hr_message"
                    for event in events_by_opportunity[item.opportunity_id]
                )
                for item in scoped
            )
            interviews = sum(
                item.status
                in {
                    ApplicationStatus.WRITTEN_TEST,
                    ApplicationStatus.INTERVIEW,
                    ApplicationStatus.OFFER,
                }
                for item in scoped
            )
            offers = sum(
                item.status is ApplicationStatus.OFFER for item in scoped
            )
            metric = {
                "directionId": direction.direction_id,
                "direction": direction.label,
                "opportunities": len(scoped),
                "applications": applied,
                "hrResponses": hr_responses,
                "interviews": interviews,
                "offers": offers,
                "hrResponseRate": _percent(hr_responses, applied),
                "interviewRate": _percent(interviews, applied),
                "offerRate": _percent(offers, applied),
            }
            direction_metrics.append(metric)
            if applied >= 5 and hr_responses == 0:
                recommendations.append(
                    f"{direction.label}已投递{applied}个但尚无HR回复，"
                    "建议复核岗位关键词、门槛和简历首屏匹配。"
                )
            elif hr_responses >= 3 and interviews == 0:
                recommendations.append(
                    f"{direction.label}已有{hr_responses}个HR回复但尚未进入笔面试，"
                    "建议优先处理该方向的要求缺口与沟通决策。"
                )
        work_counts = dict(runtime["workCounts"])
        reply_counts = dict(runtime["replyCounts"])
        manual_count = int(work_counts.get("manual_review", 0)) + int(
            reply_counts.get("manual_review", 0)
        )
        if manual_count:
            recommendations.append(
                f"当前有{manual_count}个结果不明确任务，扩大额度前应先逐项核对。"
            )
        decision_count = int(reply_counts.get("needs_user", 0)) + int(
            reply_counts.get("blocked", 0)
        )
        if decision_count:
            recommendations.append(
                f"当前有{decision_count}条HR消息需要用户决策或敏感信息处理。"
            )
        generated_at = datetime.now(timezone.utc).isoformat()
        payload: dict[str, object] = {
            "generatedAt": generated_at,
            "opportunityCount": len(opportunities),
            "opportunityStatusCounts": dict(status_counts),
            "applicationEventCounts": dict(event_counts),
            "workQueueCounts": work_counts,
            "replyQueueCounts": reply_counts,
            "subsystemHealth": runtime["subsystemHealth"],
            "directionMetrics": direction_metrics,
            "recommendations": list(dict.fromkeys(recommendations)),
        }
        attribution = CandidateConversionAttributionService(
            self.repository,
            self.store,
        ).snapshot()
        payload["conversionAttribution"] = attribution
        payload["recommendations"] = list(
            dict.fromkeys(
                [
                    *payload["recommendations"],
                    *attribution["recommendations"],
                ]
            )
        )
        if record:
            self.store.save_metrics_snapshot(
                generated_at[:10],
                payload,
            )
        payload["history"] = self.store.list_metrics_snapshots(30)
        return payload
