from __future__ import annotations

from dataclasses import dataclass

from .assessment_freshness import assessment_freshness
from .candidate_automation_store import CandidateAutomationStore
from .career_models import ApplicationStatus
from .career_store import CareerRepository
from .resume_studio import ResumeStudioRepository


@dataclass(frozen=True, slots=True)
class CandidateDashboardMetric:
    key: str
    label: str
    value: int
    detail: str
    tone: str


@dataclass(frozen=True, slots=True)
class CandidateDashboardAction:
    title: str
    detail: str
    target: str
    tone: str


@dataclass(frozen=True, slots=True)
class CandidateDashboardSnapshot:
    candidate_name: str
    target_roles: tuple[str, ...]
    metrics: tuple[CandidateDashboardMetric, ...]
    stage_counts: tuple[tuple[str, int], ...]
    actions: tuple[CandidateDashboardAction, ...]
    workspace_health: int
    health_detail: str
    automation_state: str
    automation_tone: str
    automation_detail: str
    research_coverage: int
    current_assessment_count: int
    resume_document_count: int = 0
    approved_resume_count: int = 0


class CandidateDashboardSnapshotService:
    """Build the local-only summary shown on the candidate home page."""

    STAGES = (
        (ApplicationStatus.DISCOVERED, "待调研"),
        (ApplicationStatus.RESEARCHING, "调研中"),
        (ApplicationStatus.READY, "准备投递"),
        (ApplicationStatus.APPLIED, "已投递"),
        (ApplicationStatus.HR_CHAT, "HR沟通"),
        (ApplicationStatus.WRITTEN_TEST, "笔试"),
        (ApplicationStatus.INTERVIEW, "面试"),
        (ApplicationStatus.OFFER, "Offer"),
    )

    def __init__(
        self,
        repository: CareerRepository,
        automation_store: CandidateAutomationStore,
    ) -> None:
        self.repository = repository
        self.automation_store = automation_store

    def build(self) -> CandidateDashboardSnapshot:
        profile = self.repository.load_profile()
        opportunities = self.repository.list_opportunities()
        active_opportunities = [
            item
            for item in opportunities
            if item.status
            not in {ApplicationStatus.REJECTED, ApplicationStatus.ARCHIVED}
        ]
        runtime = self.automation_store.runtime_status()
        settings = self.automation_store.load_settings()
        reply_counts = runtime.get("replyCounts", {})
        work_counts = runtime.get("workCounts", {})
        if not isinstance(reply_counts, dict):
            reply_counts = {}
        if not isinstance(work_counts, dict):
            work_counts = {}

        stage_counts_by_status = {
            status: sum(item.status == status for item in opportunities)
            for status, _ in self.STAGES
        }
        active_count = len(active_opportunities)
        archived_count = sum(
            item.status == ApplicationStatus.ARCHIVED
            for item in opportunities
        )
        ready_count = stage_counts_by_status[ApplicationStatus.READY]
        interview_count = (
            stage_counts_by_status[ApplicationStatus.WRITTEN_TEST]
            + stage_counts_by_status[ApplicationStatus.INTERVIEW]
        )
        needs_review = sum(
            int(reply_counts.get(status, 0))
            for status in (
                "needs_user",
                "manual_review",
                "blocked",
                "awaiting_external_authorization",
            )
        ) + int(work_counts.get("manual_review", 0))

        current_assessment_count = sum(
            assessment_freshness(
                self.repository,
                item.opportunity_id,
            )["current"]
            for item in active_opportunities
        )
        research_coverage = sum(
            bool(
                self.repository.list_research_evidence_context(
                    item.opportunity_id
                )
            )
            for item in active_opportunities[:100]
        )
        resume_repository = ResumeStudioRepository(self.repository)
        resume_documents = resume_repository.list_documents(
            profile.profile_id,
        )
        approved_resume_count = sum(
            (
                head := resume_repository.head_revision(item.resume_id)
            )
            is not None
            and head.status == "approved"
            for item in resume_documents
        )

        evidence_ready = bool(
            profile.skills or profile.projects or profile.work_experience
        )
        profile_ready = bool(profile.display_name and profile.target_roles)
        health_checks = (
            profile_ready,
            evidence_ready,
            bool(active_opportunities),
            bool(active_opportunities)
            and current_assessment_count == len(active_opportunities),
        )
        workspace_health = round(sum(health_checks) * 100 / len(health_checks))
        health_detail = (
            f"档案{'已完整' if profile_ready else '待补充'}｜"
            f"能力证据{'可用' if evidence_ready else '待确认'}｜"
            f"当前评估 {current_assessment_count}/{len(active_opportunities)}"
        )

        if runtime.get("enabled") is not True:
            automation_state = "后台闭环未启用"
            automation_tone = "muted"
        elif runtime.get("paused") is True:
            automation_state = "后台闭环已暂停"
            automation_tone = "warning"
        elif runtime.get("ownerId"):
            automation_state = "后台闭环运行中"
            automation_tone = "positive"
        else:
            automation_state = "后台闭环等待进程"
            automation_tone = "warning"
        external_state = (
            "外部执行已开启"
            if settings.get("executionEnabled") is True
            else "外部执行保持关闭"
        )
        automation_detail = (
            f"{automation_state}｜{external_state}｜"
            f"待投递 {int(work_counts.get('pending', 0))}｜"
            f"待自动回复 {int(reply_counts.get('ready_for_automation', 0))}｜"
            "待发送授权 "
            f"{int(reply_counts.get('awaiting_external_authorization', 0))}"
        )

        actions: list[CandidateDashboardAction] = []
        if needs_review:
            actions.append(
                CandidateDashboardAction(
                    "确认 HR 回复与人工复核项",
                    f"当前有 {needs_review} 项需要候选人判断，优先处理可避免错过沟通窗口。",
                    "communication",
                    "warning",
                )
            )
        if interview_count:
            actions.append(
                CandidateDashboardAction(
                    "准备进行中的笔试与面试",
                    f"当前有 {interview_count} 个岗位进入笔试或面试阶段。",
                    "interview",
                    "positive",
                )
            )
        if ready_count:
            actions.append(
                CandidateDashboardAction(
                    "检查准备投递岗位",
                    f"有 {ready_count} 个岗位已进入准备投递阶段，建议核对简历与首轮消息。",
                    "opportunities",
                    "primary",
                )
            )
        if active_opportunities and research_coverage < min(
            len(active_opportunities),
            100,
        ):
            actions.append(
                CandidateDashboardAction(
                    "补齐企业与岗位研究",
                    (
                        f"前 {min(len(active_opportunities), 100)} 个在跟岗位中，"
                        f"{research_coverage} 个已有可引用研究证据。"
                    ),
                    "opportunities",
                    "primary",
                )
            )
        if not opportunities:
            actions.append(
                CandidateDashboardAction(
                    "导入第一批目标岗位",
                    "从浏览器岗位采集或岗位分析页开始，建立可比较的求职队列。",
                    "browser",
                    "primary",
                )
            )
        if not profile_ready or not evidence_ready:
            actions.append(
                CandidateDashboardAction(
                    "完善职业档案与能力证据",
                    "先补齐目标岗位、技能和可核实经历，后续分析与回复才有可靠事实基础。",
                    "profile",
                    "warning",
                )
            )
        elif not resume_documents:
            actions.append(
                CandidateDashboardAction(
                    "建立第一份简历事实母版",
                    "职业档案和能力证据已可用，可以生成事实母版并继续制作岗位专属版本。",
                    "resume",
                    "primary",
                )
            )
        if not actions:
            actions.append(
                CandidateDashboardAction(
                    "查看岗位优先队列",
                    "当前没有明显阻断项，可以按综合分继续推进最优岗位。",
                    "pipeline",
                    "positive",
                )
            )

        metrics = (
            CandidateDashboardMetric(
                "active",
                "在跟岗位",
                active_count,
                (
                    f"当前研究池 {active_count} 个；"
                    f"历史归档 {archived_count} 个"
                ),
                "blue",
            ),
            CandidateDashboardMetric(
                "ready",
                "准备投递",
                ready_count,
                "材料与岗位条件已进入投前检查",
                "violet",
            ),
            CandidateDashboardMetric(
                "interview",
                "笔试 / 面试",
                interview_count,
                "优先准备临近流程与高价值岗位",
                "green",
            ),
            CandidateDashboardMetric(
                "review",
                "待我确认",
                needs_review,
                "深度回复、结果未知或风险项",
                "amber",
            ),
        )
        stage_counts = tuple(
            (label, stage_counts_by_status[status])
            for status, label in self.STAGES
        )
        return CandidateDashboardSnapshot(
            candidate_name="求职者",
            target_roles=tuple(profile.target_roles),
            metrics=metrics,
            stage_counts=stage_counts,
            actions=tuple(actions[:4]),
            workspace_health=workspace_health,
            health_detail=health_detail,
            automation_state=automation_state,
            automation_tone=automation_tone,
            automation_detail=automation_detail,
            research_coverage=research_coverage,
            current_assessment_count=current_assessment_count,
            resume_document_count=len(resume_documents),
            approved_resume_count=approved_resume_count,
        )
