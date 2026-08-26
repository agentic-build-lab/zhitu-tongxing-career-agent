from __future__ import annotations

from dataclasses import replace

from .candidate_evidence import CandidateEvidenceService
from .career_analysis import analyze_opportunity
from .career_models import (
    ApplicationStatus,
    CandidateProfile,
    CareerScoringSettings,
    JobOpportunity,
    OpportunityAssessment,
)
from .career_store import CareerRepository


CURRENT_OPPORTUNITY_STATUSES = frozenset(
    {
        ApplicationStatus.DISCOVERED,
        ApplicationStatus.RESEARCHING,
        ApplicationStatus.READY,
        ApplicationStatus.APPLIED,
        ApplicationStatus.HR_CHAT,
        ApplicationStatus.WRITTEN_TEST,
        ApplicationStatus.INTERVIEW,
        ApplicationStatus.OFFER,
    }
)


class OpportunityAssessmentRefreshService:
    """Recompute derived job scores after candidate or requirement changes."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def _shared_inputs(
        self,
    ) -> tuple[CandidateProfile, CareerScoringSettings, dict[str, object]]:
        return (
            self.repository.load_profile(),
            self.repository.load_scoring_settings(),
            CandidateEvidenceService(self.repository).confirmed_snapshot(
                purpose="analysis"
            ),
        )

    def _with_requirement_ledger(
        self,
        opportunity: JobOpportunity,
    ) -> JobOpportunity:
        """Build an analysis-only JD that includes later HR requirements."""

        requirement_texts = [
            item.requirement_text.strip()
            for item in self.repository.list_job_requirements(
                opportunity.opportunity_id
            )
            if item.requirement_text.strip()
        ]
        combined = "\n".join(
            dict.fromkeys(
                value
                for value in (
                    opportunity.jd_text.strip(),
                    opportunity.role_responsibilities.strip(),
                    *requirement_texts,
                )
                if value
            )
        )
        if not combined or combined == opportunity.jd_text.strip():
            return opportunity
        return replace(opportunity, jd_text=combined)

    def refresh(self, opportunity_id: str) -> dict[str, object]:
        assessment = self.build(opportunity_id)
        self.repository.save_assessment(assessment)
        return {
            "opportunityId": assessment.opportunity_id,
            "totalScore": assessment.total_score,
            "weightedScore": assessment.weighted_score,
            "salaryScore": assessment.salary_score,
            "inputFingerprint": assessment.input_fingerprint,
        }

    def build(self, opportunity_id: str) -> OpportunityAssessment:
        """Build a current server-owned assessment without persisting it."""

        opportunity = self.repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise ValueError("岗位不存在")
        profile, settings, candidate_evidence = self._shared_inputs()
        analysis_opportunity = self._with_requirement_ledger(opportunity)
        assessment = analyze_opportunity(
            profile,
            analysis_opportunity,
            settings,
            candidate_evidence=candidate_evidence,
        )
        return assessment

    def refresh_current(self) -> dict[str, object]:
        profile, settings, candidate_evidence = self._shared_inputs()
        refreshed: list[dict[str, object]] = []
        errors: list[dict[str, str]] = []
        for opportunity in self.repository.list_opportunities():
            if (
                opportunity.status not in CURRENT_OPPORTUNITY_STATUSES
                or opportunity.data_quality_state == "stale"
            ):
                continue
            try:
                analysis_opportunity = self._with_requirement_ledger(opportunity)
                assessment = analyze_opportunity(
                    profile,
                    analysis_opportunity,
                    settings,
                    candidate_evidence=candidate_evidence,
                )
                self.repository.save_assessment(assessment)
                refreshed.append(
                    {
                        "opportunityId": opportunity.opportunity_id,
                        "totalScore": assessment.total_score,
                        "weightedScore": assessment.weighted_score,
                        "salaryScore": assessment.salary_score,
                        "inputFingerprint": assessment.input_fingerprint,
                    }
                )
            except Exception as exc:  # keep a saved profile outcome explicit
                errors.append(
                    {
                        "opportunityId": opportunity.opportunity_id,
                        "error": str(exc),
                    }
                )
        return {
            "refreshedCount": len(refreshed),
            "failedCount": len(errors),
            "assessments": refreshed,
            "errors": errors,
        }
