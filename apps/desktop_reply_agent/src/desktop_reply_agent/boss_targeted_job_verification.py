from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
from urllib.parse import urlparse

from candidate_platform_plugins import PlatformExecutionApprovalStore

from .boss_job_adapter import BossJobAdapter
from .career_models import ApplicationStatus
from .career_store import CareerRepository
from .job_import_service import JobImportService
from .job_listing_status import (
    ACTIVE_PUBLIC,
    TERMINAL_LISTING_STATUSES,
    normalize_listing_status,
)
from .job_source_adapter import BrowserJobListing
from .recruiter_activity import recruiter_activity_signal


ATTEMPT_KEY_PREFIX = "boss_exact_target_verification_v2"


@dataclass(frozen=True, slots=True)
class TargetedVerificationResult:
    status: str
    campaign_id: str = ""
    opportunity_id: str = ""
    listing_status: str = ""
    created: int = 0
    updated: int = 0

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class BossTargetedJobVerificationService:
    """Verify at most once the exact saved BOSS job covered by a campaign."""

    def __init__(
        self,
        repository: CareerRepository,
        adapter: BossJobAdapter,
        approval_store: PlatformExecutionApprovalStore,
    ) -> None:
        self.repository = repository
        self.adapter = adapter
        self.approval_store = approval_store
        self.import_service = JobImportService(repository)

    @staticmethod
    def _attempt_key(campaign_id: str, opportunity_id: str) -> str:
        # Campaigns rotate when the master switch is renewed. Keep attempts
        # job-global so rotation can never turn a failed page operation into an
        # automatic retry.
        del campaign_id
        digest = sha256(opportunity_id.strip().encode("utf-8")).hexdigest()
        return f"{ATTEMPT_KEY_PREFIX}:{digest}"

    def _matching_target(self):  # type: ignore[no-untyped-def]
        campaigns = self.approval_store.list_automation_campaigns(
            include_inactive=False
        )
        opportunities = sorted(
            self.repository.list_opportunities(),
            key=lambda value: (
                recruiter_activity_signal(value).score,
                recruiter_activity_signal(value).fresh,
                bool(value.recruiter_activity_text),
                value.recruiter_activity_observed_at,
            ),
            reverse=True,
        )
        for opportunity in opportunities:
            status = normalize_listing_status(opportunity.listing_status)
            if status in TERMINAL_LISTING_STATUSES:
                continue
            if opportunity.status not in {
                ApplicationStatus.DISCOVERED,
                ApplicationStatus.RESEARCHING,
                ApplicationStatus.READY,
            }:
                continue
            host = (urlparse(opportunity.source_url).hostname or "").casefold()
            if host not in {"zhipin.com", "www.zhipin.com", "m.zhipin.com"}:
                continue
            if not opportunity.source_external_id.strip():
                continue
            for campaign in campaigns:
                campaign_id = str(campaign["campaignId"])
                if str(campaign["pluginName"]) != "boss_jobs_candidate":
                    continue
                source_provenance = opportunity.field_provenance.get(
                    "source_url", {}
                )
                if (
                    isinstance(source_provenance, dict)
                    and source_provenance.get(
                        "campaignBoundExactTargetSnapshot"
                    )
                    is True
                    and source_provenance.get("campaignId") == campaign_id
                ):
                    continue
                prior_attempt = self.repository.load_integration_state(
                    self._attempt_key(campaign_id, opportunity.opportunity_id)
                )
                if prior_attempt is not None and not (
                    str(prior_attempt.get("status", "")) == "completed"
                    and str(prior_attempt.get("campaignId", "")) != campaign_id
                ):
                    # Failed, ambiguous and in-flight reads remain permanently
                    # fail-closed.  A previous confirmed read may be refreshed
                    # only by a different, explicitly created campaign.
                    continue
                if self.approval_store.find_matching_automation_campaign(
                    plugin_name="boss_jobs_candidate",
                    target_url=opportunity.source_url,
                    job_title=opportunity.job_title,
                    campaign_id=campaign_id,
                    action_kind="application",
                ) is not None:
                    return opportunity, campaign_id
        return None

    def has_matching_target(self) -> bool:
        return self._matching_target() is not None

    def attempt_state(self, opportunity_id: str) -> dict[str, object] | None:
        return self.repository.load_integration_state(
            self._attempt_key("", opportunity_id)
        )

    def execute_next(self, *, headless: bool) -> TargetedVerificationResult:
        matched = self._matching_target()
        if matched is None:
            return TargetedVerificationResult(status="no_target")
        opportunity, campaign_id = matched
        attempt_key = self._attempt_key(campaign_id, opportunity.opportunity_id)
        attempted = self.repository.load_integration_state(attempt_key)
        refresh_after_completed = bool(
            attempted is not None
            and str(attempted.get("status", "")) == "completed"
            and str(attempted.get("campaignId", "")) != campaign_id
        )
        if attempted is not None and not refresh_after_completed:
            return TargetedVerificationResult(
                status="already_attempted",
                campaign_id=campaign_id,
                opportunity_id=opportunity.opportunity_id,
                listing_status=opportunity.listing_status,
            )
        started_at = datetime.now(timezone.utc).isoformat()
        started_payload = {
            "status": "started",
            "campaignId": campaign_id,
            "opportunityId": opportunity.opportunity_id,
            "startedAt": started_at,
        }
        if refresh_after_completed:
            started_payload["previousCompletedCampaignId"] = str(
                attempted.get("campaignId", "")
            )
            self.repository.save_integration_state(attempt_key, started_payload)
        else:
            self.repository.create_integration_state_if_absent(
                attempt_key,
                started_payload,
            )
        template = BrowserJobListing(
            external_id=opportunity.source_external_id,
            source=opportunity.source or self.adapter.display_name,
            company_name=opportunity.company_name,
            job_title=opportunity.job_title,
            city=opportunity.city,
            salary_text=opportunity.salary_text,
            detail_url=opportunity.source_url,
            jd_text=opportunity.jd_text,
            employment_type=opportunity.employment_type,
            listing_status=opportunity.listing_status,
            raw_metadata={
                "campaign_id": campaign_id,
                "opportunity_id": opportunity.opportunity_id,
            },
        )
        try:
            verified = self.adapter.verify_job_detail(template, headless=headless)
            imported = self.import_service.import_listings([verified])
        except Exception as exc:
            self.repository.save_integration_state(
                attempt_key,
                {
                    "status": "failed",
                    "campaignId": campaign_id,
                    "opportunityId": opportunity.opportunity_id,
                    "startedAt": started_at,
                    "completedAt": datetime.now(timezone.utc).isoformat(),
                    "reason": str(exc)[:1_000],
                    "retryAllowed": False,
                },
            )
            raise
        self.repository.save_integration_state(
            attempt_key,
            {
                "status": "completed",
                "campaignId": campaign_id,
                "opportunityId": opportunity.opportunity_id,
                "startedAt": started_at,
                "completedAt": datetime.now(timezone.utc).isoformat(),
                "listingStatus": verified.listing_status,
                "resolvedExternalId": verified.external_id,
                "alreadyContacted": bool(
                    verified.raw_metadata.get("already_contacted")
                ),
                "compatibleReplacement": bool(
                    verified.raw_metadata.get(
                        "campaign_bound_compatible_replacement"
                    )
                ),
                "retryAllowed": False,
            },
        )
        resolved_opportunity_id = (
            imported.opportunity_ids[0]
            if imported.opportunity_ids
            else opportunity.opportunity_id
        )
        resolved_opportunity = self.repository.get_opportunity(
            resolved_opportunity_id
        )
        already_contacted = bool(
            verified.raw_metadata.get("already_contacted")
        )
        if already_contacted and resolved_opportunity is not None:
            if resolved_opportunity.status not in {
                ApplicationStatus.WRITTEN_TEST,
                ApplicationStatus.INTERVIEW,
                ApplicationStatus.OFFER,
                ApplicationStatus.REJECTED,
                ApplicationStatus.ARCHIVED,
            }:
                resolved_opportunity.status = ApplicationStatus.HR_CHAT
                resolved_opportunity.next_action = (
                    "BOSS 可见页面已显示继续沟通；禁止重复投递，后续只处理现有会话"
                )
                self.repository.upsert_opportunity(resolved_opportunity)
        return TargetedVerificationResult(
            status="already_contacted" if already_contacted else "verified",
            campaign_id=campaign_id,
            opportunity_id=resolved_opportunity_id,
            listing_status=verified.listing_status,
            created=imported.created,
            updated=imported.updated,
        )
