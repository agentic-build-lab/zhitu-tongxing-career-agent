from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from hashlib import sha256
import json
from typing import Any, Iterable

from .application_readiness import ApplicationReadinessService
from .assessment_freshness import assessment_freshness
from .candidate_evidence import CandidateEvidenceService
from .career_analysis import infer_employment_type
from .career_data_quality import UNKNOWN_SALARY_MARKERS
from .career_models import ApplicationStatus, CompanyResearchEvidence, utc_now_iso
from .career_preference_signals import salary_cash_range
from .career_store import CareerRepository
from .career_workflow import CORE_RESEARCH_CATEGORIES, CareerWorkflowService
from .opportunity_compensation import build_opportunity_compensation
from .opportunity_query_service import (
    build_application_strategy,
    build_location_context,
    build_next_action,
)
from .company_research import (
    CATEGORY_LABELS,
    RESEARCH_CATEGORIES,
    CompanyResearchService,
)


DECISION_LABELS = {
    "closed": "流程已结束",
    "pipeline_active": "已进入招聘流程",
    "offer_review": "Offer待分析",
    "preference_mismatch": "不符合当前求职偏好",
    "manual_review": "需要人工复核",
    "pending_data": "补齐资料后再判断",
    "strong_apply": "高优先级候选岗位",
    "consider_apply": "建议继续评估",
    "low_priority": "低优先级保留",
}

VALUE_LABELS = {
    "closed": "流程已结束",
    "pipeline_active": "已进入招聘流程",
    "offer_review": "Offer待分析",
    "manual_review": "风险复核后决定",
    "unknown": "待完成评分",
    "strong_apply": "高优先级候选岗位",
    "consider_apply": "建议继续评估",
    "low_priority": "低优先级保留",
}

CONFIDENCE_LABELS = {
    "missing": "资料不足",
    "baseline_only": "仅有规则初筛",
    "stale": "结论已过期",
    "critical_unknowns": "存在关键未知",
    "evidence_sufficient": "当前证据可用于决策",
}

PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def _candidate_preferences_payload(
    profile: object,
    *,
    include_private_preferences: bool,
) -> dict[str, Any]:
    personal_constraints = str(getattr(profile, "personal_constraints", ""))
    return {
        "profileId": str(getattr(profile, "profile_id", "primary")),
        "targetRoles": list(getattr(profile, "target_roles", [])),
        "preferredCities": list(getattr(profile, "preferred_cities", [])),
        "salary": {
            "minimumMonthlyK": int(getattr(profile, "salary_min_k", 0)) or None,
            "maximumMonthlyK": int(getattr(profile, "salary_max_k", 0)) or None,
            "targetMinimumMonthlyK": int(
                getattr(profile, "salary_target_min_k", 0)
            )
            or None,
            "targetMaximumMonthlyK": int(
                getattr(profile, "salary_target_max_k", 0)
            )
            or None,
            "floorUsesListedLowerEndpoint": True,
        },
        "preferredIndustries": list(
            getattr(profile, "preferred_industries", [])
        ),
        "excludedIndustries": list(getattr(profile, "excluded_industries", [])),
        "preferredWorkScenarios": list(
            getattr(profile, "preferred_work_scenarios", [])
        ),
        "preferredCompanyStages": list(
            getattr(profile, "preferred_company_stages", [])
        ),
        "preferredEmploymentTypes": list(
            getattr(profile, "preferred_employment_types", [])
        ),
        "preferredWorkModes": list(getattr(profile, "preferred_work_modes", [])),
        "acceptableWorkSchedules": list(
            getattr(profile, "acceptable_work_schedules", [])
        ),
        "careerGoal": str(getattr(profile, "career_goal", "")),
        "hardConstraints": {
            "configured": bool(personal_constraints),
            "personalConstraints": (
                personal_constraints if include_private_preferences else None
            ),
            "redacted": bool(personal_constraints and not include_private_preferences),
        },
    }


def _preference_judgment(
    profile: object,
    opportunity: object,
    compensation: dict[str, Any],
) -> dict[str, Any]:
    monthly_floor = compensation["monthlySalary"].get("lowK")
    candidate_floor = int(getattr(profile, "salary_min_k", 0)) or None
    salary_meets = (
        None
        if monthly_floor is None or candidate_floor is None
        else float(monthly_floor) >= candidate_floor
    )
    employment_type = infer_employment_type(opportunity)
    preferred_types = list(getattr(profile, "preferred_employment_types", []))
    employment_mismatch = bool(
        preferred_types
        and employment_type
        and employment_type not in preferred_types
    )
    city = str(getattr(opportunity, "city", "")).casefold().replace("市", "").strip()
    preferred_cities = [
        str(value).casefold().replace("市", "").strip()
        for value in getattr(profile, "preferred_cities", [])
        if str(value).strip()
    ]
    city_meets = (
        None
        if not city or not preferred_cities
        else any(value in city or city in value for value in preferred_cities)
    )
    excluded_industries = [
        str(value).casefold()
        for value in getattr(profile, "excluded_industries", [])
        if str(value).strip()
    ]
    industry_text = " ".join(
        (
            str(getattr(opportunity, "industry_outlook", "")),
            str(getattr(opportunity, "company_notes", "")),
            str(getattr(opportunity, "jd_text", "")),
        )
    ).casefold()
    excluded_industry_matches = [
        value for value in excluded_industries if value in industry_text
    ]
    hard_mismatch = bool(
        salary_meets is False or employment_mismatch or excluded_industry_matches
    )
    unknowns = []
    if monthly_floor is None:
        unknowns.append("salary_floor")
    if not employment_type:
        unknowns.append("employment_type")
    if city_meets is None:
        unknowns.append("city_preference")
    return {
        "state": (
            "mismatch"
            if hard_mismatch
            else "unknown"
            if unknowns
            else "partial"
            if city_meets is False
            else "meets"
        ),
        "salaryFloor": {
            "listedLowerK": monthly_floor,
            "candidateMinimumK": candidate_floor,
            "meets": salary_meets,
            "comparisonRule": "listed_lower_endpoint_gte_candidate_floor",
        },
        "cityMeets": city_meets,
        "employmentType": employment_type,
        "employmentTypeMismatch": employment_mismatch,
        "excludedIndustryMatches": excluded_industry_matches,
        "unknowns": unknowns,
        "viewBasis": {
            "sections": [
                "candidatePreferences",
                "compensationAndConditions",
                "commute",
                "jobDescriptionAndRequirements",
            ]
        },
    }


def _count_by(values: Iterable[object], attribute: str) -> dict[str, int]:
    counts = Counter(str(getattr(value, attribute, "") or "unknown") for value in values)
    return dict(sorted(counts.items()))


def _salary_is_known(value: str) -> bool:
    normalized = " ".join(value.casefold().split())
    return bool(normalized) and any(character.isdigit() for character in normalized) and not any(
        marker in normalized for marker in UNKNOWN_SALARY_MARKERS
    )


def _covers_category(evidence: CompanyResearchEvidence) -> bool:
    if evidence.category == "role_responsibilities":
        return evidence.confidence >= 70
    return True


def _safe_candidate_claims(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    claims = snapshot.get("claims", [])
    if not isinstance(claims, list):
        return []
    allowed = (
        "claimId",
        "evidenceId",
        "evidenceType",
        "claimType",
        "title",
        "statement",
        "canonicalName",
        "skills",
        "technicalStack",
        "tags",
        "metrics",
        "useScopes",
    )
    return [
        {key: item.get(key) for key in allowed if key in item}
        for item in claims
        if isinstance(item, dict)
    ]


def _requirement_evidence_map(
    requirements: list[object],
    candidate_claims: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    mapped: list[dict[str, Any]] = []
    for requirement in requirements:
        canonical = str(getattr(requirement, "canonical_name", "")).casefold().strip()
        category = str(getattr(requirement, "category", ""))
        matching: list[dict[str, Any]] = []
        for claim in candidate_claims:
            claim_type = str(claim.get("claimType", ""))
            evidence_type = str(claim.get("evidenceType", ""))
            if category == "education" and not (
                claim_type == "education" or evidence_type == "education"
            ):
                continue
            if category == "certificate" and not (
                claim_type == "certificate" or evidence_type == "certificate"
            ):
                continue
            if category == "experience" and not (
                claim_type in {"experience", "responsibility"}
                or evidence_type == "work"
            ):
                continue
            claim_terms = {
                str(value).casefold().strip()
                for value in [
                    claim.get("canonicalName", ""),
                    *claim.get("skills", []),
                    *claim.get("technicalStack", []),
                ]
                if str(value).strip()
            }
            statement = str(claim.get("statement", "")).casefold()
            exact_match = bool(canonical and canonical in claim_terms)
            statement_match = bool(
                canonical and len(canonical) >= 2 and canonical in statement
            )
            if exact_match or statement_match:
                matching.append(claim)
        if matching:
            state = "supported"
            note = "存在用户确认的候选人证据；仍需人工核对熟练度与岗位语境"
        elif category == "skill" and getattr(requirement, "learnability", "") == "quick":
            state = "quick_gap"
            note = "尚无已确认能力证据，要求账本标记为可快速补齐"
        elif (
            getattr(requirement, "importance", "") == "required"
            or getattr(requirement, "learnability", "") == "constraint"
        ):
            state = "requires_review"
            note = "明确要求尚无对应的已确认候选人证据，必须人工复核"
        else:
            state = "unknown"
            note = "尚未建立要求与已确认候选人证据的可靠映射"
        mapped.append(
            {
                "requirementId": str(getattr(requirement, "requirement_id", "")),
                "category": category,
                "canonicalName": str(getattr(requirement, "canonical_name", "")),
                "importance": str(getattr(requirement, "importance", "")),
                "learnability": str(getattr(requirement, "learnability", "")),
                "matchState": state,
                "candidateClaimIds": sorted(
                    str(item.get("claimId", "")) for item in matching
                ),
                "candidateEvidenceIds": sorted(
                    {
                        str(item.get("evidenceId", ""))
                        for item in matching
                        if item.get("evidenceId")
                    }
                ),
                "note": note,
            }
        )
    return mapped


class OpportunityDecisionDossierService:
    """Build one deterministic, attributable decision view for a local job.

    The dossier only reads authoritative local state. It never browses, sends a
    message, submits an application, or promotes an unverified claim to fact.
    """

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def build(
        self,
        opportunity_id: str,
        *,
        include_private_preferences: bool = False,
    ) -> dict[str, Any]:
        return self._build(
            opportunity_id,
            retries_remaining=1,
            include_private_preferences=include_private_preferences,
        )

    def _build(
        self,
        opportunity_id: str,
        *,
        retries_remaining: int,
        include_private_preferences: bool,
    ) -> dict[str, Any]:
        normalized_id = opportunity_id.strip()
        opportunity = self.repository.get_opportunity(normalized_id)
        if opportunity is None:
            raise ValueError("岗位不存在")

        profile = self.repository.load_profile()
        assessment = self.repository.get_assessment(normalized_id)
        requirements = self.repository.list_job_requirements(normalized_id)
        evidence = self.repository.list_research_evidence_context(normalized_id)
        research_plan = CompanyResearchService(self.repository).build_plan(normalized_id)
        candidate_snapshot = CandidateEvidenceService(self.repository).confirmed_snapshot(
            purpose="analysis"
        )
        safe_candidate_claims = _safe_candidate_claims(candidate_snapshot)
        readiness = ApplicationReadinessService(self.repository).evaluate(normalized_id)
        workflow_service = CareerWorkflowService(self.repository)
        workflow = workflow_service.plan(normalized_id)
        bindings = workflow_service.binding_fingerprints(normalized_id)
        analysis_artifact = workflow_service.artifact_freshness(
            normalized_id,
            "job_analysis",
        )

        assessment_freshness_state = assessment_freshness(
            self.repository,
            normalized_id,
        )
        assessment_current = bool(assessment_freshness_state["current"])
        assessment_stale_reasons = list(assessment_freshness_state["reasons"])
        deep_analysis_current = bool(
            assessment_current
            and analysis_artifact["current"]
            and assessment
            and (
                assessment.generated_at == analysis_artifact["createdAt"]
                or assessment.generated_at > analysis_artifact["createdAt"]
            )
        )
        if assessment is None:
            analysis_state = "missing"
        elif deep_analysis_current:
            analysis_state = "current"
        elif analysis_artifact["state"] == "stale" or not assessment_current:
            analysis_state = "stale"
        else:
            analysis_state = "baseline_only"

        collected_categories = {
            item.category for item in evidence if _covers_category(item)
        }
        verified_categories = {
            item.category
            for item in evidence
            if item.claim_type == "verified_fact" and item.confidence >= 60
        }
        missing_categories = [
            category for category in RESEARCH_CATEGORIES if category not in collected_categories
        ]
        missing_verified_core = sorted(CORE_RESEARCH_CATEGORIES - verified_categories)

        verified_negative_risks = self._risk_payload(
            evidence,
            claim_type="verified_fact",
        )
        reported_negative_risks = self._risk_payload(
            evidence,
            claim_type="reported_claim",
        )
        model_inferred_negative_risks = self._risk_payload(
            evidence,
            claim_type="model_inference",
        )
        unknown_negative_risks = self._risk_payload(
            evidence,
            claim_type="unknown",
        )
        mixed_stance_categories = self._mixed_stance_categories(evidence)
        citations = self._citations(evidence)

        requirement_payload = [asdict(item) for item in requirements]
        decision = self._decision(
            opportunity=opportunity,
            assessment=assessment,
            assessment_current=assessment_current,
            analysis_state=analysis_state,
            workflow=workflow,
            missing_verified_core=missing_verified_core,
            verified_negative_risks=verified_negative_risks,
        )
        missing_information = self._missing_information(
            opportunity=opportunity,
            assessment=assessment,
            assessment_current=assessment_current,
            requirements=requirements,
            missing_categories=missing_categories,
            missing_verified_core=missing_verified_core,
            candidate_evidence_count=int(candidate_snapshot.get("evidenceCount", 0)),
            mixed_stance_categories=mixed_stance_categories,
        )
        salary_cash = salary_cash_range(opportunity.salary_text)
        compensation = build_opportunity_compensation(opportunity, requirements)
        location_context = build_location_context(
            self.repository,
            normalized_id,
        )
        candidate_preferences = _candidate_preferences_payload(
            profile,
            include_private_preferences=include_private_preferences,
        )
        candidate_location_snapshot = self._candidate_location_snapshot()
        candidate_preferences.update(
            {
                "recruitmentProcessPreference": candidate_location_snapshot[
                    "recruitmentProcessPreference"
                ],
                "commutePreference": candidate_location_snapshot[
                    "commutePreference"
                ],
                "preferredRegions": candidate_location_snapshot[
                    "preferredRegions"
                ],
                "candidateLocationAnchors": candidate_location_snapshot[
                    "candidateLocationAnchors"
                ],
            }
        )
        application_strategy = build_application_strategy(
            assessment if assessment_current else None,
            self.repository.load_scoring_settings(),
        )
        preference_judgment = _preference_judgment(
            profile,
            opportunity,
            compensation,
        )

        dossier: dict[str, Any] = {
            "contractVersion": "1.1",
            "generatedAt": utc_now_iso(),
            "opportunity": {
                "opportunityId": opportunity.opportunity_id,
                "companyName": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "city": opportunity.city,
                "salaryText": opportunity.salary_text,
                "employmentType": infer_employment_type(opportunity),
                "status": opportunity.status.value,
                "dataQualityState": opportunity.data_quality_state,
                "source": opportunity.source,
                "sourceUrl": opportunity.source_url,
                "sourceTitle": opportunity.source_title,
                "updatedAt": opportunity.updated_at,
                "lastVerifiedAt": opportunity.last_verified_at,
                "expiresAt": opportunity.expires_at,
            },
            "decision": decision,
            "preferenceJudgment": preference_judgment,
            "applicationStrategy": application_strategy,
            "candidatePreferences": candidate_preferences,
            "freshness": {
                "inputsCurrent": opportunity.data_quality_state != "stale" and assessment_current,
                "opportunityCurrent": opportunity.data_quality_state != "stale",
                "assessmentAvailable": assessment is not None,
                "assessmentCurrent": assessment_current,
                "analysisState": analysis_state,
                "deepAnalysisCurrent": deep_analysis_current,
                "analysisArtifact": analysis_artifact,
                "staleReasons": assessment_stale_reasons,
                "assessmentFreshnessMethod": assessment_freshness_state["method"],
                "savedAssessmentInputFingerprint": assessment_freshness_state[
                    "savedInputFingerprint"
                ],
                "currentAssessmentInputFingerprint": assessment_freshness_state[
                    "currentInputFingerprint"
                ],
                "profileUpdatedAt": profile.updated_at,
                "opportunityUpdatedAt": opportunity.updated_at,
                "assessmentGeneratedAt": assessment.generated_at if assessment else "",
                "newestResearchCapturedAt": max(
                    (item.captured_at for item in evidence),
                    default="",
                ),
                "researchWithoutPublishedDateCount": sum(
                    1 for item in evidence if not item.published_at.strip()
                ),
            },
            "candidateFit": {
                "assessmentAvailable": assessment is not None,
                "assessmentCurrent": assessment_current,
                "analysisState": analysis_state,
                "deepAnalysisCurrent": deep_analysis_current,
                "totalScore": assessment.total_score if assessment else None,
                "effectiveScore": (
                    assessment.total_score if assessment else None
                ),
                "weightedScore": (
                    assessment.weighted_score if assessment else None
                ),
                "gatePenalty": (
                    assessment.gate_penalty if assessment else None
                ),
                "scoreBreakdown": (
                    {
                        "fit": assessment.fit_score,
                        "salary": assessment.salary_score,
                        "company": assessment.company_score,
                        "competition": assessment.competition_score,
                        "longTerm": assessment.long_term_score,
                    }
                    if assessment
                    else None
                ),
                "matchedSkills": list(assessment.matched_skills) if assessment else [],
                "verifiedMatchedSkills": (
                    list(assessment.verified_matched_skills)
                    if assessment
                    else []
                ),
                "evidenceGapSkills": (
                    list(assessment.evidence_gap_skills)
                    if assessment
                    else []
                ),
                "skillEvidenceMaturity": (
                    dict(assessment.skill_evidence_maturity)
                    if assessment
                    else {}
                ),
                "quickLearnGaps": list(assessment.quick_learn_gaps) if assessment else [],
                "blockingGaps": list(assessment.blocking_gaps) if assessment else [],
                "applicationLane": (
                    readiness.get("applicationLane", "hold")
                ),
                "applicationLaneReasons": list(
                    readiness.get("applicationLaneReasons", [])
                ),
                "evidenceCompensationActions": (
                    list(assessment.evidence_compensation_actions)
                    if assessment
                    else []
                ),
                "interviewFocus": list(assessment.interview_focus) if assessment else [],
                "recommendation": assessment.recommendation if assessment else "",
                "explanation": assessment.explanation if assessment else "",
                "confirmedEvidence": {
                    "evidenceCount": int(candidate_snapshot.get("evidenceCount", 0)),
                    "claimCount": int(candidate_snapshot.get("claimCount", 0)),
                    "fingerprint": str(candidate_snapshot.get("fingerprint", "")),
                    "claims": safe_candidate_claims,
                },
            },
            "requirements": {
                "count": len(requirements),
                "byCategory": _count_by(requirements, "category"),
                "byImportance": _count_by(requirements, "importance"),
                "byLearnability": _count_by(requirements, "learnability"),
                "items": requirement_payload,
                "candidateEvidenceMap": _requirement_evidence_map(
                    requirements,
                    safe_candidate_claims,
                ),
                "mappingRule": (
                    "仅将结构化要求与用户确认声明做保守的规范名称/原文匹配；"
                    "未匹配不等于候选人一定不具备，必须人工复核。"
                ),
            },
            "research": {
                "evidenceCount": len(evidence),
                "collectedCoveragePercent": round(
                    len(collected_categories) / len(RESEARCH_CATEGORIES) * 100,
                    1,
                ),
                "verifiedCoveragePercent": round(
                    len(verified_categories) / len(RESEARCH_CATEGORIES) * 100,
                    1,
                ),
                "decisionReadyCorePercent": round(
                    (
                        len(CORE_RESEARCH_CATEGORIES - set(missing_verified_core))
                        / len(CORE_RESEARCH_CATEGORIES)
                        * 100
                    ),
                    1,
                ),
                "collectedCategories": sorted(collected_categories),
                "missingCategories": missing_categories,
                "verifiedCategories": sorted(verified_categories),
                "missingVerifiedCoreCategories": missing_verified_core,
                "claimTypeCounts": _count_by(evidence, "claim_type"),
                "verifiedNegativeRisks": verified_negative_risks,
                "reportedNegativeRisks": reported_negative_risks,
                "modelInferredNegativeRisks": model_inferred_negative_risks,
                "unknownNegativeRisks": unknown_negative_risks,
                "mixedStanceCategories": mixed_stance_categories,
                "citations": citations,
                "nextResearchCategories": list(
                    dict.fromkeys(
                        [
                            *missing_verified_core,
                            *list(research_plan.get("recommendedCategories", [])),
                        ]
                    )
                ),
            },
            "compensationAndConditions": {
                "salaryText": opportunity.salary_text,
                "salaryKnown": _salary_is_known(opportunity.salary_text),
                "salaryCash": (
                    salary_cash.to_dict()
                    if salary_cash is not None
                    else None
                ),
                "compensation": compensation,
                "fixedAnnualCash": compensation["fixedAnnualCash"],
                "estimatedTotalAnnualIncome": compensation[
                    "estimatedTotalAnnualIncome"
                ],
                "city": opportunity.city,
                "employmentType": infer_employment_type(opportunity),
                "workSchedule": opportunity.work_schedule,
                "travelRequirements": self._category_summaries(
                    evidence, "travel_requirements"
                ),
                "salaryBenefitsEvidence": self._category_summaries(
                    evidence, "salary_benefits"
                ),
                "interviewFormat": opportunity.interview_format,
                "writtenTest": opportunity.written_test,
                "interviewDifficulty": opportunity.interview_difficulty,
                "interviewTopics": opportunity.interview_topics,
            },
            "commute": {
                **location_context,
                "candidatePreference": candidate_location_snapshot[
                    "commutePreference"
                ],
            },
            "jobDescriptionAndRequirements": {
                "jdText": opportunity.jd_text,
                "roleResponsibilities": opportunity.role_responsibilities,
                "requirements": requirement_payload,
                "source": {
                    "origin": "jd",
                    "sourceUrl": opportunity.source_url,
                    "sourceTitle": opportunity.source_title,
                    "lastVerifiedAt": opportunity.last_verified_at,
                },
            },
            "recruitmentProcess": {
                "candidatePreference": candidate_location_snapshot[
                    "recruitmentProcessPreference"
                ],
                "job": {
                    "interviewFormat": opportunity.interview_format or None,
                    "writtenTest": opportunity.written_test or None,
                    "interviewDifficulty": opportunity.interview_difficulty or None,
                    "interviewTopics": opportunity.interview_topics or None,
                },
            },
            "application": readiness,
            "workflow": workflow,
            "stages": {
                "applicationStage": opportunity.status.value,
                "researchState": (
                    "decision_ready"
                    if not missing_verified_core
                    else "partial"
                    if evidence
                    else "missing"
                ),
                "workflowStage": str(workflow.get("stage", "")),
            },
            "missingInformation": missing_information,
            "conflictsAndUnknowns": {
                "conflicts": mixed_stance_categories,
                "unknowns": missing_information,
            },
            "sources": self._unified_sources(
                opportunity=opportunity,
                requirements=requirements,
                citations=citations,
            ),
            "bindings": bindings,
            "safety": {
                "readOnly": True,
                "liveExternalWritesEnabled": False,
                "messageSendingEnabled": False,
                "applicationSubmissionEnabled": False,
                "humanReviewRequiredBeforeExternalAction": True,
            },
        }
        dossier["decision"]["viewBasis"] = {
            "sections": [
                "candidateFit",
                "requirements",
                "research",
                "compensationAndConditions",
            ]
        }
        dossier["applicationStrategy"]["viewBasis"] = {
            "sections": [
                "candidateFit",
                "requirements",
                "research",
                "application",
            ]
        }
        dossier["nextAction"] = build_next_action(
            workflow,
            missing_information,
        )
        dossier["dossierFingerprint"] = self._fingerprint(dossier)
        ending_workflow = workflow_service.plan(normalized_id)
        if ending_workflow["stateFingerprint"] != workflow["stateFingerprint"]:
            if retries_remaining:
                return self._build(
                    normalized_id,
                    retries_remaining=retries_remaining - 1,
                    include_private_preferences=include_private_preferences,
                )
            raise RuntimeError("读取岗位决策档案期间数据发生变化，请重试")
        return dossier

    def _candidate_location_snapshot(self) -> dict[str, Any]:
        from .candidate_location_repository import CandidateLocationRepository
        from .candidate_location_service import CandidateLocationService

        return CandidateLocationService(
            CandidateLocationRepository(self.repository)
        ).snapshot("primary")

    @staticmethod
    def _unified_sources(
        *,
        opportunity: object,
        requirements: list[object],
        citations: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        values: list[dict[str, Any]] = []
        source_url = str(getattr(opportunity, "source_url", ""))
        if source_url or str(getattr(opportunity, "jd_text", "")).strip():
            values.append(
                {
                    "sourceId": f"opportunity:{getattr(opportunity, 'opportunity_id', '')}:jd",
                    "origin": "jd",
                    "reference": source_url or "saved_job_description",
                    "title": str(getattr(opportunity, "source_title", "")),
                }
            )
        for requirement in requirements:
            source_kind = str(getattr(requirement, "source_kind", ""))
            values.append(
                {
                    "sourceId": f"requirement:{getattr(requirement, 'requirement_id', '')}",
                    "origin": {
                        "jd": "jd",
                        "hr_chat": "hr",
                        "manual": "user",
                    }.get(source_kind, source_kind or "unknown"),
                    "reference": f"jobRequirement:{getattr(requirement, 'requirement_id', '')}",
                    "title": str(getattr(requirement, "canonical_name", "")),
                }
            )
        values.extend(
            {
                "sourceId": str(item.get("citationKey", "")),
                "origin": "company_research",
                "reference": str(item.get("sourceUrl", "")),
                "title": str(item.get("sourceTitle", "")),
                "claimType": str(item.get("claimType", "")),
            }
            for item in citations
        )
        unique: dict[str, dict[str, Any]] = {}
        for item in values:
            unique.setdefault(str(item["sourceId"]), item)
        return list(unique.values())

    @staticmethod
    def _decision(
        *,
        opportunity: object,
        assessment: object | None,
        assessment_current: bool,
        analysis_state: str,
        workflow: dict[str, Any],
        missing_verified_core: list[str],
        verified_negative_risks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        status = getattr(opportunity, "status")
        stage = str(workflow.get("stage", ""))
        score = int(getattr(assessment, "total_score", 0)) if assessment else None
        reasons: list[str] = []
        if status in {ApplicationStatus.REJECTED, ApplicationStatus.ARCHIVED}:
            code = "closed"
            reasons.append(f"当前流程状态为{status.value}")
        elif status is ApplicationStatus.OFFER:
            code = "offer_review"
            reasons.append("已收到Offer，下一步应核对薪资、条款、风险和长期价值")
        elif status in {
            ApplicationStatus.APPLIED,
            ApplicationStatus.HR_CHAT,
            ApplicationStatus.WRITTEN_TEST,
            ApplicationStatus.INTERVIEW,
        }:
            code = "pipeline_active"
            reasons.append(f"当前已进入招聘流程：{status.value}")
        elif stage == "employment_type_blocked":
            code = "preference_mismatch"
            reasons.extend(str(item) for item in workflow.get("blockers", []))
        elif verified_negative_risks:
            code = "manual_review"
            reasons.append("存在已核实的高可信负面风险")
        elif not assessment_current or analysis_state != "current" or missing_verified_core:
            code = "pending_data"
            if not assessment_current:
                reasons.append("岗位匹配分析缺失或已过期")
            elif analysis_state == "baseline_only":
                reasons.append("当前只有规则初筛，尚无绑定当前事实的深度岗位分析")
            elif analysis_state == "stale":
                reasons.append("深度岗位分析已过期")
            if missing_verified_core:
                reasons.append(
                    "企业核心研究待核实："
                    + "、".join(CATEGORY_LABELS.get(item, item) for item in missing_verified_core)
                )
        elif stage == "application_eligibility_review":
            code = "manual_review"
            reasons.extend(str(item) for item in workflow.get("blockers", []))
        elif score is not None and score >= 75:
            code = "strong_apply"
            reasons.append(f"当前综合评分{score}/100，达到高优先级阈值")
        elif score is not None and score >= 60:
            code = "consider_apply"
            reasons.append(f"当前综合评分{score}/100，可继续准备和比较")
        else:
            code = "low_priority"
            reasons.append(
                f"当前综合评分{score}/100，建议低优先级保留"
                if score is not None
                else "缺少可用评分"
            )
        recommendation = str(getattr(assessment, "recommendation", "") or "")
        if recommendation and recommendation not in reasons:
            reasons.append(recommendation)
        if status in {ApplicationStatus.REJECTED, ApplicationStatus.ARCHIVED}:
            value_code = "closed"
        elif status is ApplicationStatus.OFFER:
            value_code = "offer_review"
        elif status in {
            ApplicationStatus.APPLIED,
            ApplicationStatus.HR_CHAT,
            ApplicationStatus.WRITTEN_TEST,
            ApplicationStatus.INTERVIEW,
        }:
            value_code = "pipeline_active"
        elif verified_negative_risks:
            value_code = "manual_review"
        elif score is None:
            value_code = "unknown"
        elif score >= 75:
            value_code = "strong_apply"
        elif score >= 60:
            value_code = "consider_apply"
        else:
            value_code = "low_priority"
        if assessment is None:
            confidence_code = "missing"
        elif not assessment_current or analysis_state == "stale":
            confidence_code = "stale"
        elif analysis_state == "baseline_only":
            confidence_code = "baseline_only"
        elif missing_verified_core:
            confidence_code = "critical_unknowns"
        else:
            confidence_code = "evidence_sufficient"
        provisional = analysis_state != "current"
        value_label = VALUE_LABELS[value_code]
        if provisional and value_code in {
            "strong_apply",
            "consider_apply",
            "low_priority",
        }:
            value_label += "（初筛）"
        return {
            "code": code,
            "label": DECISION_LABELS[code],
            "totalScore": score,
            "workflowStage": stage,
            "workflowHumanGate": bool(workflow.get("humanGate", False)),
            "nextWorkType": str(workflow.get("nextWorkType", "")),
            "reasons": reasons,
            "valueState": {
                "code": value_code,
                "label": value_label,
                "totalScore": score,
                "provisional": provisional,
            },
            "confidenceState": {
                "code": confidence_code,
                "label": CONFIDENCE_LABELS[confidence_code],
                "missingVerifiedCoreCategories": list(missing_verified_core),
            },
            "executionState": {
                "stage": stage,
                "nextWorkType": str(workflow.get("nextWorkType", "")),
                "humanGate": bool(workflow.get("humanGate", False)),
                "liveExternalWritesEnabled": False,
            },
            "liveExternalWritesEnabled": False,
        }

    @staticmethod
    def _risk_payload(
        evidence: list[CompanyResearchEvidence],
        *,
        claim_type: str,
    ) -> list[dict[str, Any]]:
        values = []
        for item in evidence:
            if (
                item.category not in {"risk", "employee_review"}
                or item.stance != "negative"
                or item.confidence < 70
            ):
                continue
            if item.claim_type != claim_type:
                continue
            values.append(
                {
                    "citationKey": item.citation_key or item.evidence_id,
                    "category": item.category,
                    "summary": item.summary,
                    "confidence": item.confidence,
                    "claimType": item.claim_type,
                    "sourceTitle": item.source_title,
                    "sourceUrl": item.source_url,
                }
            )
        return sorted(values, key=lambda item: (-int(item["confidence"]), str(item["citationKey"])))

    @staticmethod
    def _mixed_stance_categories(
        evidence: list[CompanyResearchEvidence],
    ) -> list[dict[str, Any]]:
        values = []
        for category in RESEARCH_CATEGORIES:
            category_evidence = [item for item in evidence if item.category == category]
            positive = [item for item in category_evidence if item.stance == "positive"]
            negative = [item for item in category_evidence if item.stance == "negative"]
            if positive and negative:
                values.append(
                    {
                        "category": category,
                        "label": CATEGORY_LABELS.get(category, category),
                        "positiveEvidenceCount": len(positive),
                        "negativeEvidenceCount": len(negative),
                        "requiresReview": True,
                    }
                )
        return values

    @staticmethod
    def _citations(evidence: list[CompanyResearchEvidence]) -> list[dict[str, Any]]:
        return [
            {
                "citationKey": item.citation_key or item.evidence_id,
                "category": item.category,
                "categoryLabel": CATEGORY_LABELS.get(item.category, item.category),
                "summary": item.summary,
                "confidence": item.confidence,
                "stance": item.stance,
                "claimType": item.claim_type,
                "sourceType": item.source_type,
                "sourceTier": item.source_tier,
                "sourceTitle": item.source_title,
                "sourceUrl": item.source_url,
                "publishedAt": item.published_at,
                "capturedAt": item.captured_at,
                "scope": item.scope,
            }
            for item in sorted(
                evidence,
                key=lambda value: (
                    value.category,
                    -value.confidence,
                    value.citation_key or value.evidence_id,
                ),
            )
        ]

    @staticmethod
    def _category_summaries(
        evidence: list[CompanyResearchEvidence],
        category: str,
    ) -> list[dict[str, Any]]:
        return [
            {
                "summary": item.summary,
                "claimType": item.claim_type,
                "confidence": item.confidence,
                "citationKey": item.citation_key or item.evidence_id,
            }
            for item in evidence
            if item.category == category
        ]

    @staticmethod
    def _missing_information(
        *,
        opportunity: object,
        assessment: object | None,
        assessment_current: bool,
        requirements: list[object],
        missing_categories: list[str],
        missing_verified_core: list[str],
        candidate_evidence_count: int,
        mixed_stance_categories: list[dict[str, Any]],
    ) -> list[dict[str, str]]:
        items: list[dict[str, str]] = []

        def add(code: str, priority: str, label: str, next_action: str) -> None:
            if any(item["code"] == code for item in items):
                return
            items.append(
                {
                    "code": code,
                    "priority": priority,
                    "label": label,
                    "nextAction": next_action,
                }
            )

        detail_length = max(
            len(str(getattr(opportunity, "jd_text", "")).strip()),
            len(str(getattr(opportunity, "role_responsibilities", "")).strip()),
        )
        if getattr(opportunity, "data_quality_state", "") == "stale":
            add("stale_job", "high", "岗位资料已过期", "重新打开岗位来源并核实岗位是否仍有效")
        if detail_length < 80:
            add("job_detail", "high", "岗位JD不足80字", "补录完整职责、要求与来源")
        if not requirements:
            add("requirements", "high", "缺少结构化岗位要求", "从完整JD同步要求账本")
        if assessment is None:
            add("assessment", "high", "尚未生成岗位匹配分析", "补齐JD和研究后重新评分")
        elif not assessment_current:
            add("assessment_stale", "high", "岗位匹配分析已过期", "按最新画像、证据和JD重新分析")
        for category in missing_verified_core:
            add(
                f"verified_{category}",
                "high",
                f"{CATEGORY_LABELS.get(category, category)}尚无已核实证据",
                "优先查找一手来源并交叉核实",
            )
        if not _salary_is_known(str(getattr(opportunity, "salary_text", ""))):
            add("salary", "high", "薪资范围未知或不可量化", "从岗位页或HR处确认薪资结构")
        for category in missing_categories:
            priority = "medium" if category in {
                "interview_format",
                "written_test",
                "interview_difficulty",
                "interview_topics",
                "work_schedule",
                "travel_requirements",
                "salary_benefits",
                "role_responsibilities",
            } else "low"
            add(
                f"research_{category}",
                priority,
                f"缺少{CATEGORY_LABELS.get(category, category)}信息",
                "按研究计划补充带来源证据",
            )
        if candidate_evidence_count == 0:
            add(
                "candidate_evidence",
                "medium",
                "尚无用户确认的能力证据",
                "把项目、工作、教育或证书整理为可核验证据并由用户确认",
            )
        if mixed_stance_categories:
            add(
                "research_mixed_stance",
                "high",
                "同一研究分类同时存在正负面说法，含义尚未确认",
                "人工阅读来源并判断是不同事实、不同时期还是实际矛盾",
            )
        return sorted(
            items,
            key=lambda item: (
                PRIORITY_ORDER[item["priority"]],
                item["code"],
            ),
        )

    @staticmethod
    def _fingerprint(dossier: dict[str, Any]) -> str:
        freshness = dossier.get("freshness", {})
        decision = dossier.get("decision", {})
        workflow = dossier.get("workflow", {})
        stable = {
            "contractVersion": dossier.get("contractVersion", ""),
            "bindings": dossier.get("bindings", {}),
            "assessmentInputFingerprint": freshness.get(
                "currentAssessmentInputFingerprint",
                "",
            ),
            "analysisState": freshness.get("analysisState", ""),
            "decision": {
                "code": decision.get("code", ""),
                "totalScore": decision.get("totalScore"),
                "workflowStage": decision.get("workflowStage", ""),
                "nextWorkType": decision.get("nextWorkType", ""),
            },
            "workflow": {
                "stage": workflow.get("stage", ""),
                "blockers": workflow.get("blockers", []),
                "nextWorkType": workflow.get("nextWorkType", ""),
                "humanGate": workflow.get("humanGate", False),
            },
            "candidateEvidenceFingerprint": dossier.get("candidateFit", {})
            .get("confirmedEvidence", {})
            .get("fingerprint", ""),
            "application": {
                "draftReady": dossier.get("application", {}).get("draftReady", False),
                "applicationReady": dossier.get("application", {}).get(
                    "applicationReady",
                    False,
                ),
            },
        }
        material = json.dumps(
            stable,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return sha256(material.encode("utf-8")).hexdigest()


def format_opportunity_decision_dossier(dossier: dict[str, Any]) -> str:
    opportunity = dossier.get("opportunity", {})
    decision = dossier.get("decision", {})
    freshness = dossier.get("freshness", {})
    fit = dossier.get("candidateFit", {})
    research = dossier.get("research", {})
    conditions = dossier.get("compensationAndConditions", {})
    workflow = dossier.get("workflow", {})
    missing = dossier.get("missingInformation", [])
    lines = [
        "岗位决策档案",
        f"岗位：{opportunity.get('companyName', '')}｜{opportunity.get('jobTitle', '')}",
        f"地点与薪资：{opportunity.get('city') or '未知'}｜{opportunity.get('salaryText') or '未知'}",
        f"决策：{decision.get('label', '待判断')}",
        f"投递价值：{decision.get('valueState', {}).get('label', '待判断')}",
        f"结论可信度：{decision.get('confidenceState', {}).get('label', '待判断')}",
        f"综合评分：{fit.get('totalScore') if fit.get('totalScore') is not None else '待分析'}",
        f"当前阶段：{workflow.get('stage', '')}｜下一工作：{workflow.get('nextWorkType') or '人工处理或等待'}",
        "",
        "决策依据",
    ]
    lines.extend(f"- {item}" for item in decision.get("reasons", []))
    lines.extend(
        [
            "",
            "匹配与差距",
            "- JD与画像文本命中：" + "、".join(fit.get("matchedSkills", []))
            if fit.get("matchedSkills")
            else "- JD与画像文本命中：待分析",
            "- 有用户确认或可核验证据："
            + "、".join(fit.get("verifiedMatchedSkills", []))
            if fit.get("verifiedMatchedSkills")
            else "- 有用户确认或可核验证据：暂无",
            "- 仅画像声明、待补证据："
            + "、".join(fit.get("evidenceGapSkills", []))
            if fit.get("evidenceGapSkills")
            else "- 仅画像声明、待补证据：暂无",
            "- 可快速补齐：" + "、".join(fit.get("quickLearnGaps", []))
            if fit.get("quickLearnGaps")
            else "- 可快速补齐：暂无明确项",
            "- 阻断缺口：" + "、".join(fit.get("blockingGaps", []))
            if fit.get("blockingGaps")
            else "- 阻断缺口：暂无明确项",
            "",
            "研究与条件",
            f"- 已收集研究覆盖：{research.get('collectedCoveragePercent', 0)}%（{research.get('evidenceCount', 0)}条证据）",
            f"- 已核实研究覆盖：{research.get('verifiedCoveragePercent', 0)}%",
            f"- 薪资是否可量化：{'是' if conditions.get('salaryKnown') else '否'}",
            f"- 分析是否最新：{'是' if freshness.get('assessmentCurrent') else '否'}",
        ]
    )
    verified_risks = research.get("verifiedNegativeRisks", [])
    reported_risks = research.get("reportedNegativeRisks", [])
    lines.append(f"- 已核实高可信负面：{len(verified_risks)}条")
    lines.append(f"- 待核实负面说法：{len(reported_risks)}条")
    lines.extend(["", "优先补充"])
    if missing:
        lines.extend(
            f"- [{item.get('priority', '')}] {item.get('label', '')}；{item.get('nextAction', '')}"
            for item in missing[:12]
        )
    else:
        lines.append("- 当前无已知资料缺口")
    lines.extend(
        [
            "",
            "安全边界",
            "- 本档案只读取本地数据；不会发送消息、投递简历或点击提交。",
            f"- 档案指纹：{dossier.get('dossierFingerprint', '')}",
        ]
    )
    return "\n".join(lines)
