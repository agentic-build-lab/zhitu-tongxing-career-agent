from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
import re
from typing import Any
from urllib.parse import quote

from candidate_platform_plugins import PlatformPluginRegistry

from .application_draft import ApplicationDraftService
from .assessment_freshness import assessment_freshness
from .candidate_automation_store import CandidateAutomationStore
from .candidate_dashboard import CandidateDashboardSnapshotService
from .candidate_evidence import CandidateEvidenceService
from .career_models import (
    ApplicationStatus,
    candidate_preferences_fingerprint,
    candidate_profile_fingerprint,
    effective_application_lane,
)
from .career_preference_signals import (
    salary_preference_match,
    work_scenario_match,
)
from .career_store import CareerRepository
from .job_requirement_ledger import JobRequirementLedgerService
from .interview_evidence_positioning import (
    InterviewEvidencePositioningService,
)
from .learning_plan import LearningPlanService
from .resume_studio import ResumeStudioRepository
from .recruiter_activity import recruiter_activity_signal
from .source_document_models import SourceDocument
from .source_document_repository import SourceDocumentRepository


class CandidateWebProjection:
    """Bounded JSON projection for the local candidate web workspace."""

    HIDDEN_LOCAL_REFERENCE = "本地资料（路径已隐藏）"
    SNAPSHOT_CONTRACT_VERSION = "candidate_workspace_summary_v2"
    EAGER_FRESHNESS_MAX_OPPORTUNITIES = 30
    COLLECTION_LIMITS = {
        "opportunities": 30,
        "candidateDocuments": 30,
        "candidateEvidence": 20,
        "resumes": 20,
        "learningPlans": 20,
        "interviewEvidencePacks": 12,
        "applicationDrafts": 20,
        "conversations": 30,
        "conversationMessages": 20,
        "conversationsWithMessages": 10,
        "replies": 50,
        "platforms": 30,
        "requirementItemsPerSection": 12,
    }
    TARGET_PAYLOAD_BYTES = 192 * 1024

    def __init__(
        self,
        repository: CareerRepository,
        automation_store: CandidateAutomationStore | None = None,
        platform_registry: PlatformPluginRegistry | None = None,
    ) -> None:
        self.repository = repository
        self.automation_store = automation_store or CandidateAutomationStore(
            repository.path.with_name("candidate_automation.sqlite3")
        )
        self.platform_registry = platform_registry or PlatformPluginRegistry()
        self.dashboard_service = CandidateDashboardSnapshotService(
            repository,
            self.automation_store,
        )
        self.requirement_service = JobRequirementLedgerService(repository)
        self.resume_repository = ResumeStudioRepository(repository)
        self.source_document_repository = SourceDocumentRepository(repository)
        self.candidate_evidence_service = CandidateEvidenceService(repository)
        self.learning_plan_service = LearningPlanService(repository)
        self.application_draft_service = ApplicationDraftService(repository)
        self.interview_evidence_positioning_service = (
            InterviewEvidencePositioningService(repository)
        )

    @staticmethod
    def document_payload(document: SourceDocument) -> dict[str, Any]:
        """Return the browser-safe document projection without a local path."""

        return {
            **document.to_dict(include_private_path=False),
            "content_fingerprint": document.content_fingerprint,
        }

    @classmethod
    def document_summary_payload(
        cls,
        document: SourceDocument,
    ) -> dict[str, Any]:
        """Return bounded metadata; text/segments remain on lazy endpoints."""

        payload = cls.document_payload(document)
        payload["warnings"] = [
            cls._browser_safe_source_reference(str(item).strip())[:240]
            for item in payload.get("warnings", [])[:3]
            if str(item).strip()
        ]
        payload["detail_deferred"] = True
        payload["detail_endpoint"] = "/api/documents/lifecycle-workspace"
        return payload

    @staticmethod
    def _collection_contract(
        *,
        total_count: int,
        returned_count: int,
        limit: int,
        detail_endpoint: str,
        detail_method: str = "GET",
        count_exact: bool = True,
    ) -> dict[str, Any]:
        return {
            "totalCount": max(0, int(total_count)),
            "returnedCount": max(0, int(returned_count)),
            "limit": max(0, int(limit)),
            "truncated": total_count > returned_count or not count_exact,
            "totalCountExact": bool(count_exact),
            "selection": "most_recent_first",
            "detailEndpoint": detail_endpoint,
            "detailMethod": detail_method,
        }

    @staticmethod
    def _resume_head_summary(head: object | None) -> dict[str, Any] | None:
        if head is None:
            return None
        fields = (
            "revision_id",
            "resume_id",
            "parent_revision_id",
            "version",
            "status",
            "created_by",
            "created_at",
            "updated_at",
        )
        return {
            field_name: getattr(head, field_name)
            for field_name in fields
        }

    @staticmethod
    def _bounded_strings(
        values: object,
        *,
        limit: int = 4,
        maximum: int = 320,
    ) -> list[str]:
        if not isinstance(values, (list, tuple)):
            return []
        return [
            str(item).strip()[:maximum]
            for item in values[:limit]
            if str(item).strip()
        ]

    @classmethod
    def _assessment_summary(
        cls,
        assessment: object,
        *,
        application_lane: str,
        application_lane_reasons: list[str],
        opportunity_id: str,
    ) -> dict[str, Any]:
        raw_scorecard = getattr(assessment, "scorecard", {})
        scorecard: dict[str, dict[str, Any]] = {}
        if isinstance(raw_scorecard, dict):
            for key, raw_component in raw_scorecard.items():
                if not isinstance(raw_component, dict):
                    continue
                scorecard[str(key)] = {
                    "label": str(raw_component.get("label", ""))[:80],
                    "score": int(raw_component.get("score", 0) or 0),
                    "weight": int(raw_component.get("weight", 0) or 0),
                    "minimum": int(raw_component.get("minimum", 0) or 0),
                    "critical": int(raw_component.get("critical", 0) or 0),
                    "status": str(raw_component.get("status", "unknown"))[:32],
                    "factors": cls._bounded_strings(
                        raw_component.get("factors", []),
                        limit=2,
                        maximum=180,
                    ),
                }
        total_score = int(getattr(assessment, "total_score", 0) or 0)
        weighted_score = getattr(assessment, "weighted_score", None)
        gate_penalty = int(getattr(assessment, "gate_penalty", 0) or 0)
        return {
            "effectiveScore": total_score,
            "weightedScore": (
                int(weighted_score)
                if weighted_score is not None
                else min(100, total_score + gate_penalty)
            ),
            "recommendation": str(
                getattr(assessment, "recommendation", "")
            )[:320],
            "explanation": str(getattr(assessment, "explanation", ""))[:480],
            "scorecard": scorecard,
            "gateState": str(getattr(assessment, "gate_state", "legacy")),
            "gatePenalty": gate_penalty,
            "gateFailures": cls._bounded_strings(
                getattr(assessment, "gate_failures", []),
            ),
            "exclusionReasons": cls._bounded_strings(
                getattr(assessment, "exclusion_reasons", []),
            ),
            "blockingGaps": cls._bounded_strings(
                getattr(assessment, "blocking_gaps", []),
            ),
            "applicationLane": application_lane,
            "applicationLaneReasons": cls._bounded_strings(
                application_lane_reasons,
            ),
            "evidenceCompensationActions": cls._bounded_strings(
                getattr(assessment, "evidence_compensation_actions", []),
            ),
            "detailDeferred": True,
            "detailEndpoint": (
                f"/api/jobs/{quote(opportunity_id, safe='')}/decision-workspace"
            ),
            "detailMethod": "POST",
        }

    @classmethod
    def _bounded_requirement_report(
        cls,
        report: dict[str, object],
    ) -> dict[str, object]:
        bounded = deepcopy(report)
        limit = cls.COLLECTION_LIMITS["requirementItemsPerSection"]
        section_counts: dict[str, dict[str, object]] = {}
        for key in (
            "skillStatistics",
            "recommendedNow",
            "mediumTerm",
            "longTerm",
            "hardConstraints",
            "responsibilityStatistics",
            "commonResponsibilities",
        ):
            values = bounded.get(key)
            if isinstance(values, list):
                section_counts[key] = {
                    "totalCount": len(values),
                    "returnedCount": min(len(values), limit),
                    "limit": limit,
                    "truncated": len(values) > limit,
                }
                bounded[key] = values[:limit]
        directions = bounded.get("directionSummaries")
        if isinstance(directions, list):
            compact_directions: list[object] = []
            for value in directions[:8]:
                if not isinstance(value, dict):
                    continue
                item = dict(value)
                for key in ("topSkills", "interviewFocus", "hardConstraints"):
                    nested = item.get(key)
                    if isinstance(nested, list):
                        item[key] = nested[:3]
                compact_directions.append(item)
            bounded["directionSummaries"] = compact_directions
        bounded["detailDeferred"] = True
        bounded["detailEndpoint"] = (
            "/api/requirements/intelligence/market-workspace"
        )
        bounded["detailMethod"] = "POST"
        bounded["sectionCounts"] = section_counts
        return bounded

    @staticmethod
    def _platform_payload(plugin: object) -> dict[str, Any]:
        payload = dict(plugin.public_payload())
        payload.pop("file_path", None)
        return payload

    @staticmethod
    def _browser_safe_source_reference(value: object) -> str:
        reference = str(value).strip()
        if not reference:
            return ""
        lowered = reference.casefold()
        if lowered.startswith(("http://", "https://")):
            return reference
        if (
            lowered.startswith(("local:", "file:"))
            or reference.startswith(("/", "\\"))
            or re.search(
                r"(^|[:\s(])(?:[a-zA-Z]:[\\/]|[/\\]{2}|/)",
                reference,
            )
        ):
            return CandidateWebProjection.HIDDEN_LOCAL_REFERENCE
        if lowered.startswith(
            (
                "candidate_source:",
                "document:",
                "source_document_",
            )
        ):
            return reference
        return reference

    @classmethod
    def evidence_payload(cls, evidence: dict[str, Any]) -> dict[str, Any]:
        """Deep-copy evidence and redact local filesystem references for web UI."""

        payload = deepcopy(evidence)
        record = payload.get("record")
        if isinstance(record, dict):
            references = record.get("source_references")
            if isinstance(references, list):
                record["source_references"] = [
                    cls._browser_safe_source_reference(item)
                    for item in references
                ]
        claims = payload.get("claims")
        if isinstance(claims, list):
            for claim in claims:
                if isinstance(claim, dict) and "source_reference" in claim:
                    claim["source_reference"] = (
                        cls._browser_safe_source_reference(
                            claim.get("source_reference", "")
                        )
                    )
        return payload

    @staticmethod
    def application_draft_payload(
        draft: dict[str, object],
    ) -> dict[str, object]:
        """Expose only fields needed by the local review UI."""

        public_fields = (
            "draft_id",
            "opportunity_id",
            "resume_markdown",
            "message_draft",
            "status",
            "approval_note",
            "resume_revision_id",
            "version",
            "created_at",
            "updated_at",
            "contentCurrent",
            "sourceCurrent",
            "profileCurrent",
            "analysisContextCurrent",
            "resumeRevisionCurrent",
            "approvalCurrent",
            "liveExecutionEnabled",
            "nextStep",
        )
        return {
            field_name: draft[field_name]
            for field_name in public_fields
            if field_name in draft
        }

    @staticmethod
    def _lightweight_dashboard_payload(
        *,
        profile: object,
        opportunities: list[object],
        runtime: dict[str, object],
        settings: dict[str, object],
        resume_document_count: int,
        approved_resume_count: int,
        saved_assessment_count: int,
    ) -> dict[str, Any]:
        """Build exact cheap counts and mark expensive freshness as deferred."""

        stage_definitions = (
            (ApplicationStatus.DISCOVERED, "待调研"),
            (ApplicationStatus.RESEARCHING, "调研中"),
            (ApplicationStatus.READY, "准备投递"),
            (ApplicationStatus.APPLIED, "已投递"),
            (ApplicationStatus.HR_CHAT, "HR沟通"),
            (ApplicationStatus.WRITTEN_TEST, "笔试"),
            (ApplicationStatus.INTERVIEW, "面试"),
            (ApplicationStatus.OFFER, "Offer"),
        )
        stage_counts = {
            status: sum(getattr(item, "status", None) == status for item in opportunities)
            for status, _ in stage_definitions
        }
        active_count = sum(
            getattr(item, "status", None)
            not in {ApplicationStatus.REJECTED, ApplicationStatus.ARCHIVED}
            for item in opportunities
        )
        archived_count = sum(
            getattr(item, "status", None) == ApplicationStatus.ARCHIVED
            for item in opportunities
        )
        ready_count = stage_counts[ApplicationStatus.READY]
        interview_count = (
            stage_counts[ApplicationStatus.WRITTEN_TEST]
            + stage_counts[ApplicationStatus.INTERVIEW]
        )
        reply_counts = runtime.get("replyCounts", {})
        work_counts = runtime.get("workCounts", {})
        if not isinstance(reply_counts, dict):
            reply_counts = {}
        if not isinstance(work_counts, dict):
            work_counts = {}
        needs_review = sum(
            int(reply_counts.get(status, 0) or 0)
            for status in ("needs_user", "manual_review", "blocked")
        ) + int(work_counts.get("manual_review", 0) or 0)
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
            f"待投递 {int(work_counts.get('pending', 0) or 0)}｜"
            "主快照只展示有界摘要"
        )
        profile_ready = bool(
            getattr(profile, "display_name", "")
            and getattr(profile, "target_roles", [])
        )
        evidence_ready = bool(
            getattr(profile, "skills", [])
            or getattr(profile, "projects", "")
            or getattr(profile, "work_experience", "")
        )
        health_checks = (profile_ready, evidence_ready, bool(active_count))
        workspace_health = round(sum(health_checks) * 100 / len(health_checks))
        actions: list[dict[str, str]] = []
        if needs_review:
            actions.append(
                {
                    "title": "确认 HR 回复与人工复核项",
                    "detail": f"当前有 {needs_review} 项需要候选人判断。",
                    "target": "communication",
                    "tone": "warning",
                }
            )
        if interview_count:
            actions.append(
                {
                    "title": "准备进行中的笔试与面试",
                    "detail": f"当前有 {interview_count} 个岗位进入笔试或面试阶段。",
                    "target": "interview",
                    "tone": "positive",
                }
            )
        if ready_count:
            actions.append(
                {
                    "title": "检查准备投递岗位",
                    "detail": f"有 {ready_count} 个岗位进入投前检查。",
                    "target": "opportunities",
                    "tone": "primary",
                }
            )
        if active_count and not actions:
            actions.append(
                {
                    "title": "查看岗位优先队列",
                    "detail": "岗位详情、企业档案和决策档案将在打开时按需读取。",
                    "target": "opportunities",
                    "tone": "primary",
                }
            )
        if not opportunities:
            actions.append(
                {
                    "title": "导入第一批目标岗位",
                    "detail": "从岗位采集页建立可比较的求职队列。",
                    "target": "browser",
                    "tone": "primary",
                }
            )
        metrics = [
            {
                "key": "active",
                "label": "在跟岗位",
                "value": active_count,
                "detail": f"当前研究池 {active_count} 个；历史归档 {archived_count} 个",
                "tone": "blue",
            },
            {
                "key": "ready",
                "label": "准备投递",
                "value": ready_count,
                "detail": "材料与岗位条件已进入投前检查",
                "tone": "violet",
            },
            {
                "key": "interview",
                "label": "笔试 / 面试",
                "value": interview_count,
                "detail": "优先准备临近流程与高价值岗位",
                "tone": "green",
            },
            {
                "key": "review",
                "label": "待我确认",
                "value": needs_review,
                "detail": "深度回复、结果未知或风险项",
                "tone": "amber",
            },
        ]
        return {
            # The main workspace is intentionally anonymous. A real display name
            # belongs only in explicitly opened private resume artifacts, never in
            # the dashboard/navigation snapshot.
            "candidate_name": "求职者",
            "target_roles": list(getattr(profile, "target_roles", [])),
            "metrics": metrics,
            "stage_counts": [
                [label, stage_counts[status]]
                for status, label in stage_definitions
            ],
            "actions": actions[:4],
            "workspace_health": workspace_health,
            "health_detail": (
                f"档案{'已完整' if profile_ready else '待补充'}｜"
                f"能力证据{'可用' if evidence_ready else '待确认'}｜"
                "评分新鲜度按需读取"
            ),
            "automation_state": automation_state,
            "automation_tone": automation_tone,
            "automation_detail": automation_detail,
            "research_coverage": 0,
            "current_assessment_count": 0,
            "resume_document_count": resume_document_count,
            "approved_resume_count": approved_resume_count,
            "summary_state": "bounded_expensive_counts_deferred",
            "research_coverage_deferred": True,
            "current_assessment_count_deferred": True,
            "saved_assessment_count": saved_assessment_count,
        }

    def snapshot(self) -> dict[str, Any]:
        profile = self.repository.load_profile()
        preferences = self.repository.load_candidate_preferences(profile.profile_id)
        all_opportunities = self.repository.list_opportunities()
        current_opportunities = [
            item
            for item in all_opportunities
            if item.status is not ApplicationStatus.ARCHIVED
        ]
        opportunity_limit = self.COLLECTION_LIMITS["opportunities"]
        opportunities = current_opportunities[:opportunity_limit]
        defer_expensive_job_details = (
            len(current_opportunities) > self.EAGER_FRESHNESS_MAX_OPPORTUNITIES
        )
        runtime = self.automation_store.runtime_status()
        settings = self.automation_store.load_settings()
        requirements = self._bounded_requirement_report(
            self.requirement_service.learning_gap_report(
                limit=self.COLLECTION_LIMITS["requirementItemsPerSection"]
            )
        )
        all_conversations = self.automation_store.list_conversations(1000)
        conversation_limit = self.COLLECTION_LIMITS["conversations"]
        conversations = all_conversations[:conversation_limit]
        all_replies = self.automation_store.list_reply_queue(1000)
        replies = all_replies[: self.COLLECTION_LIMITS["replies"]]
        conversations_with_messages = conversations[
            : self.COLLECTION_LIMITS["conversationsWithMessages"]
        ]
        messages_by_conversation = {
            str(item["conversation_id"]): self.automation_store.list_conversation_messages(
                str(item["conversation_id"]),
                self.COLLECTION_LIMITS["conversationMessages"],
            )
            for item in conversations_with_messages
        }
        all_resume_documents = self.resume_repository.list_documents(
            profile.profile_id
        )
        resume_documents = all_resume_documents[
            : self.COLLECTION_LIMITS["resumes"]
        ]
        all_candidate_documents = self.source_document_repository.list_documents(
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id=profile.profile_id,
            limit=500,
        )
        candidate_documents = [
            self.document_summary_payload(document)
            for document in all_candidate_documents[
                : self.COLLECTION_LIMITS["candidateDocuments"]
            ]
        ]
        candidate_evidence_records = (
            self.repository.list_candidate_evidence_records(
                profile_id=profile.profile_id
            )
        )
        candidate_evidence = [
            self.evidence_payload(
                self.candidate_evidence_service.get(record.evidence_id)
            )
            for record in candidate_evidence_records[
                : self.COLLECTION_LIMITS["candidateEvidence"]
            ]
        ]
        all_plan_summaries = self.learning_plan_service.repository.list_plans(
            profile.profile_id
        )
        learning_plans = [
            self.learning_plan_service.get_plan(plan.plan_id)
            for plan in all_plan_summaries[
                : self.COLLECTION_LIMITS["learningPlans"]
            ]
        ]
        application_draft_limit = self.COLLECTION_LIMITS["applicationDrafts"]
        # ApplicationDraftService.list() recalculates several freshness
        # fingerprints for every row.  Fetching 1,000 rows and slicing after
        # that work made a 20-row summary take tens of seconds on a real
        # workspace.  Probe one extra raw row for truncation, but only build
        # browser payloads for the bounded rows that can actually be returned.
        application_draft_probe = self.repository.list_application_drafts(
            limit=application_draft_limit + 1
        )
        application_drafts = [
            self.application_draft_payload(draft)
            for draft in self.application_draft_service.list(
                limit=application_draft_limit
            )
        ]
        interview_evidence_packs = (
            self.interview_evidence_positioning_service.build_portfolio(
                limit=self.COLLECTION_LIMITS["interviewEvidencePacks"]
            )
        )
        resumes = []
        approved_resume_count = 0
        for document in resume_documents:
            revisions = self.resume_repository.list_revisions(document.resume_id)
            head = self.resume_repository.head_revision(document.resume_id)
            if head is not None and head.status == "approved":
                approved_resume_count += 1
            resumes.append(
                {
                    "document": asdict(document),
                    "headRevision": self._resume_head_summary(head),
                    "revisionCount": len(revisions),
                    "revisions": [
                        {
                            "revisionId": item.revision_id,
                            "version": item.version,
                            "status": item.status,
                            "actor": item.created_by,
                            "createdAt": item.created_at,
                        }
                        for item in revisions[:12]
                    ],
                    "detailDeferred": True,
                    "detailEndpoint": "/api/resumes/{revisionId}",
                }
            )
        all_platform_plugins = self.platform_registry.get_all()
        platform_limit = self.COLLECTION_LIMITS["platforms"]
        platforms = [
            self._platform_payload(plugin)
            for plugin in all_platform_plugins[: max(0, platform_limit - 1)]
        ]
        platforms.append(
            {
                "name": "generic_structured_job_page",
                "display_name": "通用结构化招聘网页",
                "version": "builtin",
                "author": "ai_career_agent",
                "description": "读取公开 JobPosting 结构化数据的只读降级连接器。",
                "countries": ["CN"],
                "website": "",
                "allowed_domains": [],
                "capabilities": ["collect_jobs"],
                "requires_login": False,
                "is_builtin": True,
                "enabled": True,
                "mode": "read_only",
            }
        )
        dashboard_payload = (
            self._lightweight_dashboard_payload(
                profile=profile,
                opportunities=all_opportunities,
                runtime=runtime,
                settings=settings,
                resume_document_count=len(all_resume_documents),
                approved_resume_count=approved_resume_count,
                saved_assessment_count=len(self.repository.assessment_scores()),
            )
            if defer_expensive_job_details
            else asdict(self.dashboard_service.build())
        )
        scoring_settings = self.repository.load_scoring_settings()
        active_statuses = {
            ApplicationStatus.DISCOVERED,
            ApplicationStatus.RESEARCHING,
            ApplicationStatus.READY,
            ApplicationStatus.APPLIED,
            ApplicationStatus.HR_CHAT,
            ApplicationStatus.WRITTEN_TEST,
            ApplicationStatus.INTERVIEW,
            ApplicationStatus.OFFER,
        }
        reply_state_priority = {
            "not_contacted": 0,
            "unknown": 1,
            "hr_contacted_first": 2,
            "awaiting_reply": 3,
            "replied": 4,
        }
        reply_activity_by_opportunity: dict[str, dict[str, object]] = {}
        for conversation in conversations:
            opportunity_id = str(
                conversation.get("opportunity_id", "")
            ).strip()
            if not opportunity_id:
                continue
            activity = self.automation_store.conversation_reply_activity(
                str(conversation.get("conversation_id", ""))
            )
            state = str(activity.get("replyState", "unknown"))
            if state not in reply_state_priority:
                state = "unknown"
            aggregate = reply_activity_by_opportunity.setdefault(
                opportunity_id,
                {
                    "replyState": "not_contacted",
                    "replyCount": 0,
                    "lastReplyAt": "",
                },
            )
            current_state = str(aggregate["replyState"])
            if (
                reply_state_priority[state]
                > reply_state_priority[current_state]
            ):
                aggregate["replyState"] = state
            aggregate["replyCount"] = int(aggregate["replyCount"]) + max(
                0,
                int(activity.get("replyCount", 0) or 0),
            )
            last_reply_at = str(activity.get("lastReplyAt", "")).strip()
            if last_reply_at > str(aggregate["lastReplyAt"]):
                aggregate["lastReplyAt"] = last_reply_at
        opportunity_payloads = []
        for item in opportunities:
            encoded_opportunity_id = quote(item.opportunity_id, safe="")
            if defer_expensive_job_details:
                score_freshness = {
                    "state": "deferred",
                    "current": False,
                }
                assessment = None
            else:
                score_freshness = assessment_freshness(
                    self.repository,
                    item.opportunity_id,
                )
                assessment = (
                    self.repository.get_assessment(item.opportunity_id)
                    if score_freshness["current"]
                    else None
                )
            salary_match = salary_preference_match(profile, item.salary_text)
            scenario_match = work_scenario_match(profile, item)
            reply_activity = reply_activity_by_opportunity.get(
                item.opportunity_id
            )
            reply_state = (
                str(reply_activity["replyState"])
                if reply_activity is not None
                else (
                    "replied"
                    if (
                        item.recruiter_reply_count > 0
                        or item.recruiter_last_reply_at
                    )
                    else "awaiting_reply"
                    if item.status
                    in {
                        ApplicationStatus.APPLIED,
                        ApplicationStatus.HR_CHAT,
                        ApplicationStatus.WRITTEN_TEST,
                        ApplicationStatus.INTERVIEW,
                        ApplicationStatus.OFFER,
                    }
                    else "not_contacted"
                )
            )
            signal_item = deepcopy(item)
            if reply_activity is not None:
                signal_item.recruiter_reply_count = max(
                    signal_item.recruiter_reply_count,
                    int(reply_activity["replyCount"]),
                )
                if (
                    str(reply_activity["lastReplyAt"])
                    > signal_item.recruiter_last_reply_at
                ):
                    signal_item.recruiter_last_reply_at = str(
                        reply_activity["lastReplyAt"]
                    )
            recruiter_signal = recruiter_activity_signal(
                signal_item,
                reply_state=reply_state,
            )
            signal_updated_at = max(
                (
                    value
                    for value in (
                        recruiter_signal.observed_at,
                        recruiter_signal.last_reply_at,
                    )
                    if value
                ),
                default="",
            )
            application_lane, application_lane_reasons = (
                effective_application_lane(assessment, scoring_settings)
                if assessment is not None
                else ("hold", ["岗位评分缺失或已过期，需先刷新分析"])
            )
            opportunity_payloads.append(
                {
                    "id": item.opportunity_id,
                    "company": item.company_name,
                    "title": item.job_title,
                    "city": item.city,
                    "salary": item.salary_text,
                    "platform": item.source,
                    "url": item.source_url[:2048],
                    "recruiter": item.recruiter_name,
                    "recruiterActivity": {
                        "activityBucket": recruiter_signal.bucket,
                        "activityLabel": recruiter_signal.label,
                        "rawActivityText": recruiter_signal.activity_text[:240],
                        "activityObservedAt": recruiter_signal.observed_at,
                        "activitySource": recruiter_signal.source,
                        "replyState": reply_state,
                        "replyObserved": recruiter_signal.reply_observed,
                        "lastRecruiterReplyAt": recruiter_signal.last_reply_at,
                        "replyCount": recruiter_signal.reply_count,
                        "signalUpdatedAt": signal_updated_at,
                        "freshness": (
                            "unknown"
                            if not recruiter_signal.observed_at
                            else "fresh"
                            if recruiter_signal.fresh
                            else "stale"
                        ),
                        "nextRefreshAt": recruiter_signal.next_refresh_at,
                        "score": recruiter_signal.score,
                        "priorityContribution": (
                            recruiter_signal.portfolio_contribution
                        ),
                        "reason": recruiter_signal.reason[:320],
                    },
                    "status": item.status.value,
                    "score": (
                        assessment.total_score
                        if assessment is not None
                        else None
                    ),
                    "scoreState": score_freshness["state"],
                    "assessment": (
                        self._assessment_summary(
                            assessment,
                            application_lane=application_lane,
                            application_lane_reasons=application_lane_reasons,
                            opportunity_id=item.opportunity_id,
                        )
                        if assessment is not None
                        else None
                    ),
                    "priority": item.priority_manual,
                    "nextAction": item.next_action[:500],
                    "active": item.status in active_statuses,
                    "hasJd": bool(item.jd_text.strip()),
                    "salaryPreference": salary_match.to_dict(),
                    "workScenarioPreference": scenario_match.to_dict(),
                    "companyProfileDeferred": True,
                    "companyProfileEndpoint": (
                        f"/api/jobs/{encoded_opportunity_id}/company-360-workspace"
                    ),
                    "companyProfileMethod": "POST",
                    "decisionDossierDeferred": True,
                    "decisionDossierEndpoint": (
                        f"/api/jobs/{encoded_opportunity_id}/decision-workspace"
                    ),
                    "decisionDossierMethod": "POST",
                }
            )
        conversation_count_exact = len(all_conversations) < 1000
        reply_count_exact = len(all_replies) < 1000
        document_count_exact = len(all_candidate_documents) < 500
        draft_count_exact = len(application_draft_probe) <= application_draft_limit
        application_draft_total = len(application_draft_probe)
        message_total = sum(
            max(0, int(item.get("message_count", 0) or 0))
            for item in all_conversations
        )
        returned_message_count = sum(
            len(items)
            for items in messages_by_conversation.values()
        )
        collection_contracts = {
            "opportunities": self._collection_contract(
                total_count=len(current_opportunities),
                returned_count=len(opportunity_payloads),
                limit=opportunity_limit,
                detail_endpoint="/api/jobs/query",
                detail_method="POST",
            ),
            "candidateDocuments": self._collection_contract(
                total_count=len(all_candidate_documents),
                returned_count=len(candidate_documents),
                limit=self.COLLECTION_LIMITS["candidateDocuments"],
                detail_endpoint="/api/documents/lifecycle-workspace",
                count_exact=document_count_exact,
            ),
            "candidateEvidence": self._collection_contract(
                total_count=len(candidate_evidence_records),
                returned_count=len(candidate_evidence),
                limit=self.COLLECTION_LIMITS["candidateEvidence"],
                detail_endpoint="",
                detail_method="NONE",
            ),
            "resumes": self._collection_contract(
                total_count=len(all_resume_documents),
                returned_count=len(resumes),
                limit=self.COLLECTION_LIMITS["resumes"],
                detail_endpoint="/api/resumes/{revisionId}",
            ),
            "learningPlans": self._collection_contract(
                total_count=len(all_plan_summaries),
                returned_count=len(learning_plans),
                limit=self.COLLECTION_LIMITS["learningPlans"],
                detail_endpoint="",
                detail_method="NONE",
            ),
            "interviewEvidencePacks": self._collection_contract(
                total_count=len(interview_evidence_packs),
                returned_count=len(interview_evidence_packs),
                limit=self.COLLECTION_LIMITS["interviewEvidencePacks"],
                detail_endpoint="/api/interview-planning/workspace",
                count_exact=(
                    len(interview_evidence_packs)
                    < self.COLLECTION_LIMITS["interviewEvidencePacks"]
                ),
            ),
            "applicationDrafts": self._collection_contract(
                total_count=application_draft_total,
                returned_count=len(application_drafts),
                limit=self.COLLECTION_LIMITS["applicationDrafts"],
                detail_endpoint="",
                detail_method="NONE",
                count_exact=draft_count_exact,
            ),
            "conversations": self._collection_contract(
                total_count=len(all_conversations),
                returned_count=len(conversations),
                limit=conversation_limit,
                detail_endpoint="/api/candidate-communication/workspace",
                count_exact=conversation_count_exact,
            ),
            "conversationMessages": self._collection_contract(
                total_count=message_total,
                returned_count=returned_message_count,
                limit=(
                    self.COLLECTION_LIMITS["conversationMessages"]
                    * self.COLLECTION_LIMITS["conversationsWithMessages"]
                ),
                detail_endpoint="/api/candidate-communication/workspace",
                count_exact=conversation_count_exact,
            ),
            "replies": self._collection_contract(
                total_count=len(all_replies),
                returned_count=len(replies),
                limit=self.COLLECTION_LIMITS["replies"],
                detail_endpoint="/api/candidate-communication/workspace",
                count_exact=reply_count_exact,
            ),
            "platforms": self._collection_contract(
                total_count=len(all_platform_plugins) + 1,
                returned_count=len(platforms),
                limit=platform_limit,
                detail_endpoint=(
                    "/api/candidate-platform-capabilities/workspace"
                ),
            ),
        }
        snapshot_contract = {
            "contractVersion": self.SNAPSHOT_CONTRACT_VERSION,
            "mode": "bounded_summary_with_lazy_details",
            "targetPayloadBytes": self.TARGET_PAYLOAD_BYTES,
            "collections": collection_contracts,
            "truncated": any(
                bool(value["truncated"])
                for value in collection_contracts.values()
            ),
            "truncationNotice": (
                "主快照仅返回最近摘要；总数、返回数和详情端点见 collections。"
            ),
            "lazyResources": {
                "companyProfiles": {
                    "includedInSnapshot": False,
                    "method": "POST",
                    "endpointTemplate": (
                        "/api/jobs/{opportunityId}/company-360-workspace"
                    ),
                },
                "documentDetails": {
                    "includedInSnapshot": False,
                    "method": "GET",
                    "endpointTemplate": (
                        "/api/documents/{documentId}/multimodal-review"
                    ),
                    "workspaceEndpoint": (
                        "/api/documents/lifecycle-workspace"
                    ),
                },
                "decisionDossiers": {
                    "includedInSnapshot": False,
                    "method": "POST",
                    "endpointTemplate": (
                        "/api/jobs/{opportunityId}/decision-workspace"
                    ),
                },
            },
            "deferredDetailFields": [
                "company_profile",
                "document_segments",
                "resume_revision_content",
                "decision_dossier",
                "full_assessment_freshness_at_scale",
            ],
            "privateLocalPathsIncluded": False,
            "externalWrite": False,
        }
        return {
            "workspaceId": "candidate_local_workspace",
            "workspaceName": "AI 求职智能体",
            "workspaceMode": "local_workspace",
            "snapshotContract": snapshot_contract,
            "profile": {
                "profileId": profile.profile_id,
                # Backward-compatible CAS alias used by the legacy editor.
                "profileFingerprint": candidate_preferences_fingerprint(preferences),
                "preferenceFingerprint": candidate_preferences_fingerprint(
                    preferences
                ),
                "preferenceVersion": preferences.version,
                "factFingerprint": candidate_profile_fingerprint(profile),
                "displayName": "求职者",
                "targetRoles": profile.target_roles,
                "skills": profile.skills,
                "education": profile.education,
                "currentCity": profile.current_city,
                "preferredCities": profile.preferred_cities,
                "preferredIndustries": profile.preferred_industries,
                "preferredWorkScenarios": profile.preferred_work_scenarios,
                "excludedIndustries": profile.excluded_industries,
                "preferredCompanyStages": profile.preferred_company_stages,
                "preferredEmploymentTypes": profile.preferred_employment_types,
                "preferredWorkModes": profile.preferred_work_modes,
                "acceptableWorkSchedules": profile.acceptable_work_schedules,
                "salaryFloorK": profile.salary_min_k,
                "salaryCeilingK": profile.salary_max_k,
                "salaryTargetMinK": profile.salary_target_min_k,
                "salaryTargetMaxK": profile.salary_target_max_k,
                "careerGoal": profile.career_goal,
                "personalConstraints": profile.personal_constraints,
            },
            "dashboard": dashboard_payload,
            "opportunities": opportunity_payloads,
            "requirements": requirements,
            "resumes": resumes,
            "candidateDocuments": candidate_documents,
            "candidateEvidence": candidate_evidence,
            "learningPlans": learning_plans,
            "interviewEvidencePacks": interview_evidence_packs,
            "applicationDrafts": application_drafts,
            "conversations": conversations,
            "messagesByConversation": messages_by_conversation,
            "replies": replies,
            "platforms": platforms,
            "platformWarnings": list(self.platform_registry.warnings),
            "automation": {
                "runtime": runtime,
                "settings": settings,
                "workItems": self.automation_store.list_work_items(100),
            },
        }
