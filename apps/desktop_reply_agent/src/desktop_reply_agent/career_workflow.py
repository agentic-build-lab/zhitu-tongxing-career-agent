from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from typing import Any

from .career_models import (
    ApplicationStatus,
    ApplicationEvent,
    CandidateProfile,
    CareerScoringSettings,
    CodexArtifact,
    CodexWorkItem,
    JobOpportunity,
    OpportunityAssessment,
    analysis_context_fingerprint as build_analysis_context_fingerprint,
    application_draft_content_hash,
    company_scope_key,
    effective_application_lane,
    effective_assessment_gate,
    job_requirements_fingerprint,
    opportunity_source_fingerprint,
    research_evidence_fingerprint,
    scoring_settings_fingerprint,
    utc_now_iso,
)
from .career_analysis import infer_employment_type, infer_work_mode
from .career_preference_signals import (
    matched_industry_preferences,
    salary_preference_match,
    work_scenario_match,
)
from .career_store import CareerRepository
from .assessment_freshness import assessment_freshness
from .recruiter_activity import recruiter_activity_signal
from .job_listing_status import (
    is_recommendation_eligible_listing_status,
    is_terminal_listing_status,
)


CORE_RESEARCH_CATEGORIES = {"company_stage", "industry_outlook", "risk"}

# This is deliberately a conservative automation threshold, not a rejection
# threshold. Jobs below it remain in the portfolio for explicit human review.
MINIMUM_AUTOMATIC_DRAFT_SCORE = 60
VERIFIED_MAJOR_RISK_CONFIDENCE = 70
UNKNOWN_GAP_MARKERS = (
    "未知",
    "待确认",
    "待核实",
    "需确认",
    "需核实",
    "尚未确认",
    "尚不清楚",
    "信息不足",
    "未披露",
    "不确定",
    "unknown",
    "unverified",
    "to confirm",
    "pending verification",
    "not disclosed",
    "insufficient information",
)
KNOWN_HARD_GAP_MARKERS = (
    "明确要求",
    "硬性",
    "必须",
    "至少",
    "不满足",
    "未达到",
    "缺少",
    "不足",
    "required",
    "must",
    "does not meet",
)

# A whole portfolio should finish jobs already closest to a useful local
# deliverable before spending time expanding thin leads.  The gaps are larger
# than every preference bonus combined, so job-detail leads can never displace
# a job whose requirements/research/analysis/draft can already be completed.
PORTFOLIO_STAGE_SCORES = {
    "job_detail_collection": 1_000,
    "requirements_sync": 2_000,
    "company_research": 3_000,
    "job_analysis": 4_000,
    "application_draft": 5_000,
    "interview_preparation": 6_000,
    "offer_analysis": 7_000,
}

PORTFOLIO_QUEUE_PRIORITIES = {
    "job_detail_collection": 70,
    "requirements_sync": 76,
    "company_research": 80,
    "job_analysis": 84,
    "application_draft": 88,
    "interview_preparation": 94,
    "offer_analysis": 96,
}


def _timestamp_after(candidate: str, baseline: str) -> bool:
    try:
        candidate_time = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
        baseline_time = datetime.fromisoformat(baseline.replace("Z", "+00:00"))
    except ValueError:
        return False
    if candidate_time.tzinfo is None or baseline_time.tzinfo is None:
        return False
    return candidate_time > baseline_time


def _fingerprint_values(values: list[str]) -> str:
    material = "\x1f".join(sorted(value.strip() for value in values if value.strip()))
    return sha256(material.encode("utf-8")).hexdigest()


class CareerWorkflowService:
    """Deterministic, resumable planner over authoritative local domain state."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def plan(self, opportunity_id: str) -> dict[str, Any]:
        opportunity = self.repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise ValueError("岗位不存在")
        profile = self.repository.load_profile()
        requirements = self.repository.list_job_requirements(opportunity.opportunity_id)
        evidence = self.repository.list_research_evidence_context(
            opportunity.opportunity_id
        )
        scoring_settings = self.repository.load_scoring_settings()
        assessment = self.repository.get_assessment(opportunity.opportunity_id)
        drafts = self.repository.list_application_drafts(opportunity.opportunity_id)
        artifacts = self.repository.list_codex_artifacts(
            opportunity_id=opportunity.opportunity_id,
            limit=500,
        )
        events = self.repository.list_events(opportunity.opportunity_id)
        latest_draft = drafts[0] if drafts else None
        source_fingerprint = opportunity_source_fingerprint(opportunity)
        profile_fingerprint = self.repository.candidate_facts_fingerprint()
        candidate_evidence = self.repository.confirmed_candidate_evidence_aggregates(
            purpose="analysis"
        )
        candidate_evidence_fingerprint = (
            self.repository.confirmed_candidate_evidence_fingerprint(
                purpose="analysis"
            )
        )
        candidate_evidence_types = {
            record.evidence_type for record, claims in candidate_evidence if claims
        }
        candidate_evidence_skills = {
            skill
            for record, claims in candidate_evidence
            for claim in claims
            for skill in (
                [*record.technical_stack, *claim.skills]
                + ([claim.canonical_name] if claim.claim_type == "skill" else [])
            )
            if skill.strip()
        }
        current_analysis_context_fingerprint = build_analysis_context_fingerprint(
            requirements=requirements,
            evidence=evidence,
            assessment=assessment,
            scoring_settings=scoring_settings,
        )
        state_material = "|".join(
            (
                profile_fingerprint,
                self.repository.assessment_input_fingerprint(
                    opportunity.opportunity_id
                ),
                source_fingerprint,
                candidate_evidence_fingerprint,
                _fingerprint_values(
                    [
                        f"{name}={value}"
                        for name, value in sorted(scoring_settings.to_dict().items())
                    ]
                ),
                ",".join(sorted(item.requirement_id for item in requirements)),
                ",".join(sorted(item.content_hash for item in evidence)),
                current_analysis_context_fingerprint,
                latest_draft.updated_at if latest_draft else "",
                ",".join(
                    sorted(
                        f"{item.artifact_id}:{item.artifact_type}:"
                        f"{item.status}:{item.updated_at}"
                        for item in artifacts
                    )
                ),
                ",".join(
                    sorted(
                        f"{item.event_type}:{item.occurred_at}:{item.note}"
                        for item in events
                    )
                ),
            )
        )
        state_fingerprint = sha256(state_material.encode("utf-8")).hexdigest()

        terminal = self._terminal_plan(opportunity, artifacts, events)
        if terminal is not None:
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage=terminal[0],
                completed=terminal[1],
                blockers=[],
                next_work_type=terminal[2],
                human_gate=False,
                state_fingerprint=state_fingerprint,
            )

        if (
            is_terminal_listing_status(opportunity.listing_status)
            or opportunity.data_quality_state == "stale"
        ):
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="listing_unavailable",
                completed=[],
                blockers=[
                    opportunity.listing_status_reason
                    or "岗位已失效、关闭或资料有效期已结束"
                ],
                next_work_type="",
                human_gate=True,
                state_fingerprint=state_fingerprint,
            )
        if not is_recommendation_eligible_listing_status(
            opportunity.listing_status
        ):
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="listing_verification_required",
                completed=[],
                blockers=[
                    opportunity.listing_status_reason
                    or "尚未取得当前详情页公开在招证据"
                ],
                next_work_type="job_detail_collection",
                human_gate=False,
                state_fingerprint=state_fingerprint,
            )

        missing_profile = [
            label
            for label, value in (
                ("学历", profile.education),
                ("专业", profile.major),
                ("目标岗位", profile.target_roles),
                ("技能", profile.skills or candidate_evidence_skills),
                (
                    "项目或工作经历",
                    profile.projects
                    or profile.work_experience
                    or bool(
                        candidate_evidence_types
                        & {"project", "publication", "work"}
                    ),
                ),
                ("职业目标", profile.career_goal),
            )
            if not value
        ]
        if missing_profile:
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="profile_required",
                completed=[],
                blockers=["候选人画像缺少：" + "、".join(missing_profile)],
                next_work_type="",
                human_gate=True,
                state_fingerprint=state_fingerprint,
            )
        completed = ["profile_ready"]
        employment_type = infer_employment_type(opportunity)
        if (
            profile.preferred_employment_types
            and employment_type
            and employment_type not in profile.preferred_employment_types
        ):
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="employment_type_blocked",
                completed=completed,
                blockers=[
                    f"岗位用工类型为{employment_type}，不在当前偏好："
                    + "、".join(profile.preferred_employment_types)
                ],
                next_work_type="",
                human_gate=True,
                state_fingerprint=state_fingerprint,
            )
        if max(
            len(opportunity.jd_text.strip()),
            len(opportunity.role_responsibilities.strip()),
        ) < 80:
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="job_detail_required",
                completed=completed,
                blockers=["岗位JD不足80字，不能可靠评分或生成草稿"],
                next_work_type="job_detail_collection",
                human_gate=False,
                state_fingerprint=state_fingerprint,
            )
        completed.append("job_detail_ready")
        if not requirements:
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="requirements_required",
                completed=completed,
                blockers=["尚未同步结构化岗位要求账本"],
                next_work_type="requirements_sync",
                human_gate=False,
                state_fingerprint=state_fingerprint,
            )
        completed.append("requirements_ready")
        covered = {
            item.category
            for item in evidence
            if item.claim_type == "verified_fact" and item.confidence >= 60
        }
        missing_research = sorted(CORE_RESEARCH_CATEGORIES - covered)
        if missing_research:
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="research_required",
                completed=completed,
                blockers=["企业研究仍缺已核实分类：" + "、".join(missing_research)],
                next_work_type="company_research",
                human_gate=False,
                state_fingerprint=state_fingerprint,
            )
        completed.append("research_ready")
        current_bindings = self.binding_fingerprints(opportunity.opportunity_id)
        analysis_artifact = self._current_artifact(
            artifact_type="job_analysis",
            artifacts=artifacts,
            binding_fingerprints=current_bindings,
        )
        assessment_current = bool(
            assessment
            and analysis_artifact
            and assessment_freshness(
                self.repository,
                opportunity.opportunity_id,
            )["current"]
            and (
                assessment.generated_at == analysis_artifact.created_at
                or _timestamp_after(
                    assessment.generated_at,
                    analysis_artifact.created_at,
                )
            )
        )
        if not assessment_current:
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="analysis_required",
                completed=completed,
                blockers=["缺少绑定当前画像、JD、要求、证据和评分设置的深度岗位分析"],
                next_work_type="job_analysis",
                human_gate=False,
                state_fingerprint=state_fingerprint,
            )
        completed.append("analysis_ready")
        qualification_blockers = self._application_qualification_blockers(
            assessment,
            evidence,
            self.repository.load_scoring_settings(),
        )
        if qualification_blockers:
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="application_eligibility_review",
                completed=completed,
                blockers=qualification_blockers,
                next_work_type="",
                human_gate=True,
                state_fingerprint=state_fingerprint,
            )
        application_lane, _application_lane_reasons = effective_application_lane(
            assessment,
            scoring_settings,
        )
        completed.append(
            "application_stretch_eligible"
            if application_lane == "stretch"
            else "application_eligible"
        )
        draft_current = bool(
            latest_draft
            and latest_draft.content_hash
            == application_draft_content_hash(
                latest_draft.resume_markdown,
                latest_draft.message_draft,
            )
            and latest_draft.source_fingerprint == source_fingerprint
            and latest_draft.profile_fingerprint == profile_fingerprint
            and latest_draft.analysis_context_fingerprint
            == current_analysis_context_fingerprint
        )
        if not draft_current:
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="draft_required",
                completed=completed,
                blockers=["缺少与最新JD绑定的岗位专属草稿"],
                next_work_type="application_draft",
                human_gate=False,
                state_fingerprint=state_fingerprint,
            )
        completed.append("draft_ready")
        approval_current = bool(
            latest_draft
            and latest_draft.status == "approved"
            and latest_draft.approved_content_hash == latest_draft.content_hash
            and latest_draft.approved_source_fingerprint == source_fingerprint
            and latest_draft.approved_profile_fingerprint == profile_fingerprint
            and latest_draft.approved_analysis_context_fingerprint
            == current_analysis_context_fingerprint
            and latest_draft.approved_at
        )
        if not approval_current:
            return self._payload(
                opportunity_id=opportunity.opportunity_id,
                stage="approval_required",
                completed=completed,
                blockers=["需要用户在可信本地界面逐岗位批准当前版本草稿"],
                next_work_type="",
                human_gate=True,
                state_fingerprint=state_fingerprint,
            )
        completed.append("approval_ready")
        return self._payload(
            opportunity_id=opportunity.opportunity_id,
            stage="external_execution_gate",
            completed=completed,
            blockers=["真实投递与真实发送总开关仍关闭"],
            next_work_type="",
            human_gate=True,
            state_fingerprint=state_fingerprint,
        )

    def seed_next(
        self,
        opportunity_id: str,
        *,
        actor: str = "codex",
    ) -> dict[str, Any]:
        plan = self.plan(opportunity_id)
        work_type = str(plan["nextWorkType"])
        if not work_type:
            return {
                "created": False,
                "reason": "当前节点需要人工处理或已经结束",
                "plan": plan,
            }
        return self._seed_plan(
            plan,
            actor=actor,
            priority=80,
            selection_source="single_opportunity",
        )

    def portfolio_plan(self, limit: int = 20) -> dict[str, Any]:
        """Rank safe local work across the portfolio without requiring a job id."""

        bounded_limit = max(1, min(int(limit), 100))
        profile = self.repository.load_profile()
        scoring_settings = self.repository.load_scoring_settings()
        candidates: list[dict[str, Any]] = []
        skipped_active: list[dict[str, str]] = []
        skipped_counts = {
            "stale": 0,
            "activeWork": 0,
            "humanGateOrWaiting": 0,
        }
        opportunities = self.repository.list_opportunities()
        for opportunity in opportunities:
            if (
                opportunity.data_quality_state == "stale"
                and opportunity.status
                in {
                    ApplicationStatus.DISCOVERED,
                    ApplicationStatus.RESEARCHING,
                    ApplicationStatus.READY,
                }
            ):
                skipped_counts["stale"] += 1
                continue
            workflow_plan = self.plan(opportunity.opportunity_id)
            work_type = str(workflow_plan["nextWorkType"])
            if not work_type or bool(workflow_plan["humanGate"]):
                skipped_counts["humanGateOrWaiting"] += 1
                continue
            active_item = self._find_active_work_item(opportunity, work_type)
            if active_item is not None:
                skipped_counts["activeWork"] += 1
                if len(skipped_active) < bounded_limit:
                    skipped_active.append(
                        {
                            "opportunityId": opportunity.opportunity_id,
                            "workType": work_type,
                            "workItemId": active_item.work_item_id,
                            "status": active_item.status,
                        }
                    )
                continue
            assessment = self.repository.get_assessment(
                opportunity.opportunity_id
            )
            if assessment and not assessment_freshness(
                self.repository,
                opportunity.opportunity_id,
            )["current"]:
                assessment = None
            candidates.append(
                self._portfolio_candidate(
                    opportunity,
                    profile,
                    workflow_plan,
                    assessment,
                    scoring_settings,
                )
            )

        candidates.sort(
            key=lambda item: (
                -int(item["ranking"]["stage"]),
                -int(item["portfolioScore"]),
                -int(item["ranking"]["assessmentQualityContribution"]),
                str(item["opportunityId"]),
            )
        )
        selected_candidates = candidates[:bounded_limit]
        selected = selected_candidates[0] if selected_candidates else None
        return {
            "contractVersion": "1.0",
            "generatedAt": utc_now_iso(),
            "selectionPolicy": {
                "stageOrder": [
                    "offer_analysis",
                    "interview_preparation",
                    "application_draft",
                    "job_analysis",
                    "company_research",
                    "requirements_sync",
                    "job_detail_collection",
                ],
                "jobDetailAfterReadyWork": True,
                "fullTimePreferred": "全职" in profile.preferred_employment_types,
                "cityPreferenceIsSoft": True,
                "salaryTargetApplied": bool(
                    profile.salary_min_k
                    or profile.salary_max_k
                    or profile.salary_target_min_k
                    or profile.salary_target_max_k
                ),
                "preferredIndustryIsBonus": True,
                "workScenarioPreferenceIsBonus": True,
                "activeSameJobAndTypeSkipped": True,
                "assessmentQualityWithinStage": True,
                "recruiterActivityIsSoftPriority": True,
                "recruiterReplyIsSoftPriority": True,
                "unknownAssessmentIsNeutral": True,
                "minimumAutomaticDraftScore": MINIMUM_AUTOMATIC_DRAFT_SCORE,
                "approvalAndLiveWriteGatesNeverCrossed": True,
            },
            "poolSize": len(opportunities),
            "eligibleCount": len(candidates),
            "returnedCount": len(selected_candidates),
            "skippedCounts": skipped_counts,
            "skippedActiveWork": skipped_active,
            "selected": selected,
            "candidates": selected_candidates,
            "liveExternalWritesEnabled": False,
        }

    def seed_portfolio_next(
        self,
        limit: int = 20,
        *,
        actor: str = "codex",
    ) -> dict[str, Any]:
        portfolio = self.portfolio_plan(limit)
        selected = portfolio["selected"]
        if not isinstance(selected, dict):
            return {
                "created": False,
                "reason": "本地岗位池没有可安全继续推进的工作",
                "portfolioPlan": portfolio,
            }
        opportunity_id = str(selected["opportunityId"])
        # Recompute immediately before enqueue so a profile/JD/evidence change
        # cannot bind the task to the stale state shown in the ranking result.
        plan = self.plan(opportunity_id)
        queued = self._seed_plan(
            plan,
            actor=actor,
            priority=int(selected["queuePriority"]),
            selection_source="portfolio",
            portfolio_score=int(selected["portfolioScore"]),
        )
        return {
            **queued,
            "selected": selected,
            "portfolioPlan": portfolio,
        }

    def binding_fingerprints(self, opportunity_id: str) -> dict[str, str]:
        """Return stable facts a claimed workflow result may never outlive."""

        opportunity = self.repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise ValueError("岗位不存在")
        requirements = sorted(
            self.repository.list_job_requirements(opportunity.opportunity_id),
            key=lambda item: item.requirement_id,
        )
        evidence = self.repository.list_research_evidence_context(
            opportunity.opportunity_id
        )
        settings = self.repository.load_scoring_settings()
        return {
            "profileFingerprint": self.repository.candidate_facts_fingerprint(),
            "opportunitySourceFingerprint": opportunity_source_fingerprint(
                opportunity
            ),
            "requirementsFingerprint": job_requirements_fingerprint(requirements),
            "evidenceFingerprint": research_evidence_fingerprint(evidence),
            "scoringSettingsFingerprint": scoring_settings_fingerprint(settings),
            "applicationStatus": opportunity.status.value,
        }

    def artifact_freshness(
        self,
        opportunity_id: str,
        artifact_type: str,
    ) -> dict[str, Any]:
        """Describe whether a Codex artifact is bound to the current local facts."""

        normalized_id = opportunity_id.strip()
        if self.repository.get_opportunity(normalized_id) is None:
            raise ValueError("岗位不存在")
        normalized_type = artifact_type.strip()
        if not normalized_type:
            raise ValueError("产物类型不能为空")
        artifacts = self.repository.list_codex_artifacts(
            opportunity_id=normalized_id,
            limit=500,
        )
        matching = [
            artifact
            for artifact in artifacts
            if artifact.artifact_type == normalized_type
            and artifact.status != "cancelled"
        ]
        current = self._current_artifact(
            artifact_type=normalized_type,
            artifacts=artifacts,
            binding_fingerprints=self.binding_fingerprints(normalized_id),
        )
        latest = matching[0] if matching else None
        return {
            "opportunityId": normalized_id,
            "artifactType": normalized_type,
            "state": "current" if current else ("stale" if latest else "missing"),
            "current": current is not None,
            "artifactId": current.artifact_id if current else "",
            "createdAt": current.created_at if current else "",
            "latestArtifactId": latest.artifact_id if latest else "",
            "latestCreatedAt": latest.created_at if latest else "",
        }

    def _seed_plan(
        self,
        plan: dict[str, Any],
        *,
        actor: str,
        priority: int,
        selection_source: str,
        portfolio_score: int = 0,
    ) -> dict[str, Any]:
        work_type = str(plan["nextWorkType"])
        opportunity_id = str(plan["opportunityId"])
        if not work_type:
            return {
                "created": False,
                "reason": "当前节点需要人工处理、等待真实事件或已经结束",
                "plan": plan,
            }
        opportunity = self.repository.get_opportunity(opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        active_item = self._find_active_work_item(opportunity, work_type)
        if active_item is not None:
            from .codex_control import CodexControlService

            return {
                "created": False,
                "reason": "同一岗位或同公司已有相同类型的待处理或已领取任务",
                "workItem": CodexControlService(self.repository).get(
                    active_item.work_item_id
                )["workItem"],
                "plan": plan,
            }

        from .codex_control import CodexControlService

        binding_fingerprints = self.binding_fingerprints(opportunity_id)
        research_scope_key = company_scope_key(opportunity)
        queued = CodexControlService(self.repository).enqueue(
            work_type=work_type,
            opportunity_id=opportunity_id,
            priority=priority,
            input_payload={
                "dedupeKey": (
                    f"workflow:active:{research_scope_key}:company_research"
                    if work_type == "company_research"
                    else f"workflow:active:{opportunity_id}:{work_type}"
                ),
                "workflowStage": plan["stage"],
                "stateFingerprint": plan["stateFingerprint"],
                "selectionSource": selection_source,
                "portfolioScore": portfolio_score,
                "safetyBoundary": "no_external_write",
                **binding_fingerprints,
            },
            actor=actor,
            dedupe_scope_key=(
                research_scope_key if work_type == "company_research" else ""
            ),
        )
        return {**queued, "plan": plan}

    def _find_active_work_item(
        self,
        opportunity: JobOpportunity,
        work_type: str,
    ) -> CodexWorkItem | None:
        if work_type == "company_research":
            return self.repository.find_active_company_research_work_item(
                company_scope_key(opportunity)
            )
        return self.repository.find_active_codex_work_item(
            opportunity_id=opportunity.opportunity_id,
            work_type=work_type,
        )

    def _current_artifact(
        self,
        *,
        artifact_type: str,
        artifacts: list[CodexArtifact],
        binding_fingerprints: dict[str, str],
    ) -> CodexArtifact | None:
        for artifact in artifacts:
            if artifact.artifact_type != artifact_type or artifact.status == "cancelled":
                continue
            work_item = self.repository.get_codex_work_item(artifact.work_item_id)
            if (
                work_item is None
                or work_item.work_type != artifact_type
                or work_item.status != "completed"
            ):
                continue
            if not (
                artifact.created_at == work_item.created_at
                or _timestamp_after(artifact.created_at, work_item.created_at)
            ):
                continue
            if all(
                str(work_item.input_payload.get(key, "")).strip() == value
                for key, value in binding_fingerprints.items()
            ):
                return artifact
        return None

    @staticmethod
    def _portfolio_candidate(
        opportunity: JobOpportunity,
        profile: CandidateProfile,
        plan: dict[str, Any],
        assessment: OpportunityAssessment | None,
        settings: CareerScoringSettings,
    ) -> dict[str, Any]:
        work_type = str(plan["nextWorkType"])
        stage_score = PORTFOLIO_STAGE_SCORES[work_type]
        employment_type = infer_employment_type(opportunity)
        preferred_types = set(profile.preferred_employment_types)
        if not preferred_types:
            employment_score = 0
            employment_state = "not_configured"
        elif employment_type in preferred_types:
            employment_score = 120
            employment_state = "preferred"
        elif not employment_type:
            employment_score = 30
            employment_state = "unknown"
        else:
            employment_score = 0
            employment_state = "not_preferred"

        work_mode = infer_work_mode(opportunity)
        normalized_city = opportunity.city.casefold().replace("市", "").strip()
        preferred_cities = {
            value.casefold().replace("市", "").strip()
            for value in profile.preferred_cities
            if value.strip()
        }
        if work_mode == "remote":
            city_score = 80
            city_state = "remote_unrestricted"
        elif not preferred_cities:
            city_score = 0
            city_state = "not_configured"
        elif not normalized_city:
            city_score = 20
            city_state = "unknown"
        elif any(
            preferred in normalized_city or normalized_city in preferred
            for preferred in preferred_cities
        ):
            city_score = 80
            city_state = "preferred"
        else:
            city_score = 0
            city_state = "outside_preference"

        salary_match = salary_preference_match(
            profile,
            opportunity.salary_text,
        )
        salary_preference_score = (
            20
            if salary_match.state == "unknown"
            else round(salary_match.score * 1.2)
        )
        salary_completeness_score = 20 if opportunity.salary_text.strip() else 0
        scenario_match = work_scenario_match(profile, opportunity)
        scenario_preference_score = (
            round(scenario_match.score * 1.4)
            if scenario_match.state == "preferred"
            else 10
            if scenario_match.state == "unknown"
            else 0
        )
        preference_text = " ".join(
            (
                opportunity.company_name,
                opportunity.job_title,
                opportunity.jd_text,
                opportunity.role_responsibilities,
                opportunity.industry_outlook,
                opportunity.company_notes,
            )
        ).casefold()
        matched_industries = list(
            matched_industry_preferences(
                profile.preferred_industries,
                preference_text,
            )
        )
        industry_preference_score = 80 if matched_industries else 0
        source_score = sum(
            (
                15 if opportunity.source_url.strip() else 0,
                10 if opportunity.source_title.strip() else 0,
                10
                if opportunity.source.strip() or opportunity.source_external_id.strip()
                else 0,
                15
                if max(
                    len(opportunity.jd_text.strip()),
                    len(opportunity.role_responsibilities.strip()),
                )
                >= 80
                else 0,
            )
        )
        manual_score = opportunity.priority_manual
        manual_portfolio_score = manual_score if assessment is None else 0
        # Missing assessment data is neutral rather than disqualifying. The
        # 1,000-point stage gaps still keep offer/interview work first, while
        # assessment quality, salary and declared preferences compete within a stage.
        assessment_quality = assessment.total_score if assessment is not None else 50
        assessment_quality_score = assessment_quality * 7
        application_lane, application_lane_reasons = (
            effective_application_lane(assessment, settings)
            if assessment is not None
            else ("legacy", [])
        )
        application_lane_score = (
            80
            if application_lane == "primary"
            else -120
            if application_lane == "stretch"
            else 0
        )
        recruiter_signal = recruiter_activity_signal(opportunity)
        recruiter_activity_score = recruiter_signal.portfolio_contribution
        portfolio_score = (
            stage_score
            + assessment_quality_score
            + application_lane_score
            + recruiter_activity_score
            + employment_score
            + city_score
            + manual_portfolio_score
            + salary_preference_score
            + salary_completeness_score
            + scenario_preference_score
            + industry_preference_score
            + source_score
        )
        queue_priority = min(
            100,
            PORTFOLIO_QUEUE_PRIORITIES[work_type]
            + manual_score // 10
            + (3 if employment_state == "preferred" else 0)
            + (2 if city_state in {"preferred", "remote_unrestricted"} else 0)
            + (3 if scenario_match.state == "preferred" else 0)
            + (
                2
                if salary_match.state
                in {"core_target", "overlaps_target", "above_target"}
                else 0
            )
            + (1 if matched_industries else 0)
            + (
                2
                if application_lane == "primary"
                else -5
                if application_lane == "stretch"
                else 0
            )
            + (
                4
                if recruiter_signal.reply_contribution >= 100
                else 3
                if recruiter_signal.reply_contribution >= 80
                else 2
                if recruiter_signal.reply_contribution >= 60
                else 1
                if recruiter_signal.reply_contribution > 0
                else 0
            )
            + (
                3
                if recruiter_signal.fresh
                and recruiter_signal.bucket == "today"
                else 2
                if recruiter_signal.fresh
                and recruiter_signal.bucket == "within_3_days"
                else 1
                if recruiter_signal.fresh
                and recruiter_signal.bucket == "within_7_days"
                else 0
            ),
        )
        reasons = [f"阶段优先：{plan['stage']}"]
        reasons.append(
            f"综合评估质量：{assessment.total_score}/100"
            if assessment is not None
            else "综合评估质量：未知，按中性值排序且不直接排除"
        )
        if application_lane == "primary":
            reasons.append("投递策略：主投")
        elif application_lane == "stretch":
            reasons.append(
                "投递策略：冲刺（"
                + "；".join(application_lane_reasons[:2])
                + "）"
            )
        if employment_state == "preferred":
            reasons.append(f"用工类型符合偏好：{employment_type}")
        elif employment_state == "not_preferred":
            reasons.append(f"用工类型不在当前偏好：{employment_type}")
        if city_state == "remote_unrestricted":
            reasons.append("岗位明确支持远程，地点不参与筛选")
        elif city_state == "preferred":
            reasons.append(f"城市符合软偏好：{opportunity.city}")
        elif city_state == "outside_preference":
            reasons.append(f"城市在软偏好之外：{opportunity.city}")
        if manual_score:
            reasons.append(f"人工优先级：{manual_score}")
        reasons.append(f"薪资偏好：{salary_match.label}")
        reasons.append(f"HR活跃与回复：{recruiter_signal.reason}")
        if scenario_match.state in {"preferred", "unknown"}:
            reasons.append(f"工作场景：{scenario_match.label}")
        if matched_industries:
            reasons.append(f"行业偏好命中：{'、'.join(matched_industries)}")
        reasons.append(
            "资料完整度："
            f"薪资{'有' if salary_completeness_score else '无'}，"
            f"来源{source_score}/50"
        )
        return {
            "opportunityId": opportunity.opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "status": opportunity.status.value,
            "stage": plan["stage"],
            "nextWorkType": work_type,
            "workflowStateFingerprint": plan["stateFingerprint"],
            "portfolioScore": portfolio_score,
            "queuePriority": queue_priority,
            "applicationLane": application_lane,
            "applicationLaneReasons": application_lane_reasons,
            "ranking": {
                "stage": stage_score,
                "assessmentQuality": (
                    assessment.total_score if assessment is not None else None
                ),
                "assessmentQualityContribution": assessment_quality_score,
                "assessmentState": "assessed" if assessment is not None else "unknown",
                "applicationLane": application_lane,
                "applicationLaneContribution": application_lane_score,
                "recruiterActivityBucket": recruiter_signal.bucket,
                "recruiterActivityLabel": recruiter_signal.label,
                "recruiterReplyObserved": recruiter_signal.reply_observed,
                "recruiterReplyContribution": (
                    recruiter_signal.reply_contribution
                ),
                "recruiterActivityContribution": recruiter_activity_score,
                "blockingGapCount": (
                    len(assessment.blocking_gaps) if assessment is not None else 0
                ),
                "employmentPreference": employment_score,
                "employmentState": employment_state,
                "citySoftPreference": city_score,
                "cityState": city_state,
                "manualPriority": manual_score,
                "salaryPreference": salary_preference_score,
                "salaryState": salary_match.state,
                "salaryLabel": salary_match.label,
                "salaryCompleteness": salary_completeness_score,
                "workScenarioPreference": scenario_preference_score,
                "workScenarioState": scenario_match.state,
                "workScenarioLabel": scenario_match.label,
                "preferredIndustry": industry_preference_score,
                "matchedIndustries": matched_industries,
                "sourceCompleteness": source_score,
            },
            "reasons": reasons,
        }

    @staticmethod
    def _application_qualification_blockers(
        assessment: OpportunityAssessment,
        evidence: list[Any],
        settings: CareerScoringSettings,
    ) -> list[str]:
        """Explain why an analyzed job must stop before automatic drafting."""

        blockers: list[str] = []
        application_lane, application_lane_reasons = effective_application_lane(
            assessment,
            settings,
        )
        stretch_eligible = application_lane == "stretch"
        if (
            assessment.total_score < MINIMUM_AUTOMATIC_DRAFT_SCORE
            and not stretch_eligible
        ):
            weighted_score = (
                assessment.weighted_score
                if assessment.weighted_score is not None
                else min(
                    100,
                    assessment.total_score + assessment.gate_penalty,
                )
            )
            blockers.append(
                f"岗位有效综合分为{assessment.total_score}/100"
                f"（原始加权分{weighted_score}/100，"
                f"门槛扣分{assessment.gate_penalty}），"
                "低于自动生成投递草稿门槛"
                f"{MINIMUM_AUTOMATIC_DRAFT_SCORE}；需人工确认，是否淘汰仍以单项门槛为准。"
            )
        gate_state, gate_reasons = effective_assessment_gate(assessment, settings)
        if gate_state != "pass" and not stretch_eligible:
            blockers.append(
                "五项单项及格线未全部通过："
                + (
                    "；".join(dict.fromkeys(gate_reasons[:8]))
                    if gate_reasons
                    else gate_state
                )
                + "。该岗位不会进入自动草稿阶段。"
            )
        if application_lane in {"hold", "excluded"} and not blockers:
            blockers.append(
                (
                    "投递策略为暂缓："
                    if application_lane == "hold"
                    else "投递策略为排除："
                )
                + "；".join(
                    application_lane_reasons[:8]
                    or ["当前不满足主投或冲刺准入条件"]
                )
            )

        known_gaps = [
            gap.strip()
            for gap in assessment.blocking_gaps
            if gap.strip()
            and (
                any(marker in gap.casefold() for marker in KNOWN_HARD_GAP_MARKERS)
                or not any(
                    marker in gap.casefold() for marker in UNKNOWN_GAP_MARKERS
                )
            )
        ]
        if known_gaps:
            blockers.append(
                "存在明确资格或能力硬缺口："
                + "；".join(known_gaps[:5])
                + "。需人工判断是否具备可接受的迁移证据或补齐方案。"
            )

        major_risks = [
            item
            for item in evidence
            if item.category in {"risk", "employee_review"}
            and item.claim_type == "verified_fact"
            and item.stance == "negative"
            and item.confidence >= VERIFIED_MAJOR_RISK_CONFIDENCE
        ]
        if major_risks:
            risk_summaries = [
                f"[{item.citation_key or item.evidence_id}] {item.summary}"
                for item in major_risks[:3]
            ]
            blockers.append(
                "存在已核实的重大负面风险："
                + "；".join(risk_summaries)
                + "。必须人工复核后才能继续生成投递草稿。"
            )
        return blockers

    def _terminal_plan(
        self,
        opportunity: JobOpportunity,
        artifacts: list[CodexArtifact],
        events: list[ApplicationEvent],
    ) -> tuple[str, list[str], str] | None:
        status = opportunity.status
        if status is ApplicationStatus.APPLIED:
            return "application_submitted", ["application_recorded"], ""
        if status is ApplicationStatus.HR_CHAT:
            return "awaiting_hr_message", ["application_recorded"], ""
        if status in {ApplicationStatus.WRITTEN_TEST, ApplicationStatus.INTERVIEW}:
            current_artifact = self._current_artifact(
                artifact_type="interview_preparation",
                artifacts=artifacts,
                binding_fingerprints=self.binding_fingerprints(
                    opportunity.opportunity_id
                ),
            )
            stage_baseline = self._stage_event_baseline(
                opportunity,
                events,
                prefixes=("interview", "written_test"),
            )
            fresh = bool(
                current_artifact
                and _timestamp_after(current_artifact.created_at, stage_baseline)
            )
            if fresh:
                return (
                    "interview_preparation_ready",
                    ["application_recorded", "interview_preparation_ready"],
                    "",
                )
            return "interview_preparation", ["application_recorded"], "interview_preparation"
        if status is ApplicationStatus.OFFER:
            current_artifact = self._current_artifact(
                artifact_type="offer_analysis",
                artifacts=artifacts,
                binding_fingerprints=self.binding_fingerprints(
                    opportunity.opportunity_id
                ),
            )
            stage_baseline = self._stage_event_baseline(
                opportunity,
                events,
                prefixes=("offer",),
            )
            fresh = bool(
                current_artifact
                and _timestamp_after(current_artifact.created_at, stage_baseline)
            )
            if fresh:
                return (
                    "offer_analysis_ready",
                    ["application_recorded", "offer_received", "offer_analysis_ready"],
                    "",
                )
            return "offer_analysis", ["application_recorded", "offer_received"], "offer_analysis"
        if status in {ApplicationStatus.REJECTED, ApplicationStatus.ARCHIVED}:
            return "closed", ["workflow_closed"], ""
        return None

    @staticmethod
    def _stage_event_baseline(
        opportunity: JobOpportunity,
        events: list[ApplicationEvent],
        *,
        prefixes: tuple[str, ...],
    ) -> str:
        baseline = opportunity.updated_at
        for event in events:
            event_type = str(event.event_type).strip().casefold()
            relevant = event_type == "status_changed" or any(
                event_type.startswith(prefix) for prefix in prefixes
            )
            if relevant and _timestamp_after(event.occurred_at, baseline):
                baseline = event.occurred_at
        return baseline

    @staticmethod
    def _payload(
        *,
        opportunity_id: str,
        stage: str,
        completed: list[str],
        blockers: list[str],
        next_work_type: str,
        human_gate: bool,
        state_fingerprint: str,
    ) -> dict[str, Any]:
        return {
            "contractVersion": "1.0",
            "opportunityId": opportunity_id,
            "stage": stage,
            "completedConditions": completed,
            "blockers": blockers,
            "nextWorkType": next_work_type,
            "canSeedAutomatically": bool(next_work_type),
            "humanGate": human_gate,
            "stateFingerprint": state_fingerprint,
            "liveExternalWritesEnabled": False,
        }
