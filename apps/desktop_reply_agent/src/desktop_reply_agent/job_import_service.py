from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from .candidate_evidence import CandidateEvidenceService
from .career_analysis import (
    analyze_opportunity,
    infer_employment_type,
    normalize_employment_type,
)
from .career_models import JobOpportunity, normalize_company_identity, utc_now_iso
from .career_store import CareerRepository
from .job_source_adapter import BrowserJobListing
from .job_listing_status import (
    ACTIVE_PUBLIC,
    NEEDS_LIVE_VERIFICATION,
    UNKNOWN,
    evaluate_job_listing_status,
    is_terminal_listing_status,
)
from .job_requirement_ledger import extract_job_requirements
from .recruiter_activity import (
    activity_observation_is_newer,
    extract_recruiter_activity_text,
)


@dataclass(frozen=True, slots=True)
class JobImportResult:
    created: int
    updated: int
    skipped: int
    opportunity_ids: tuple[str, ...]
    rejected_terminal: int = 0


class JobImportService:
    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    @staticmethod
    def _opportunity_id(listing: BrowserJobListing) -> str:
        material = "|".join(
            (
                listing.source.casefold(),
                listing.external_id.casefold(),
                listing.detail_url.casefold(),
                listing.company_name.casefold(),
                listing.job_title.casefold(),
            )
        )
        return f"job_{sha256(material.encode('utf-8')).hexdigest()[:16]}"

    def import_listings(
        self,
        listings: list[BrowserJobListing],
        *,
        search_direction_id: str = "",
        search_direction: str = "",
        discovery_keyword: str = "",
        discovery_task_id: str = "",
    ) -> JobImportResult:
        direction_id = search_direction_id.strip()
        direction_label = search_direction.strip()
        if bool(direction_id) != bool(direction_label):
            raise ValueError("搜索方向标识与名称必须同时提供")
        existing = self.repository.list_opportunities()
        by_source_key = {
            (item.source.casefold(), item.source_external_id.casefold()): item
            for item in existing
            if item.source_external_id.strip()
        }
        by_url = {
            item.source_url.casefold(): item
            for item in existing
            if item.source_url.strip()
        }
        by_opportunity_id = {item.opportunity_id: item for item in existing}
        created = 0
        updated = 0
        skipped = 0
        rejected_terminal = 0
        identifiers: list[str] = []
        profile = self.repository.load_profile()
        settings = self.repository.load_scoring_settings()
        candidate_evidence = CandidateEvidenceService(
            self.repository
        ).confirmed_snapshot(purpose="analysis")
        for listing in listings:
            if not listing.job_title.strip():
                skipped += 1
                continue
            source_key = (listing.source.casefold(), listing.external_id.casefold())
            has_source_identity = bool(
                listing.source.strip() and listing.external_id.strip()
            )
            fallback_id = self._opportunity_id(listing)
            opportunity = (
                by_source_key.get(source_key) if has_source_identity else None
            )
            if opportunity is None and listing.detail_url.strip():
                opportunity = by_url.get(listing.detail_url.casefold())
            if opportunity is None:
                opportunity = by_opportunity_id.get(fallback_id)
            is_new = opportunity is None
            status_decision = evaluate_job_listing_status(
                source=listing.source,
                url=listing.detail_url or listing.source_page_url,
                visible_status_text=str(
                    listing.raw_metadata.get("visible_status_text", "")
                ),
                semantic_text=str(
                    listing.raw_metadata.get("semantic_status_text", "")
                ),
                raw_metadata=listing.raw_metadata,
                explicit_status=listing.listing_status,
            )
            effective_listing_status = (
                NEEDS_LIVE_VERIFICATION
                if status_decision.status == UNKNOWN
                else status_decision.status
            )
            if status_decision.terminal and is_new:
                # Keep the rejection count for audit, but never create a normal
                # opportunity from a listing already known to be unavailable.
                skipped += 1
                rejected_terminal += 1
                continue
            if opportunity is None:
                if not listing.company_name.strip():
                    # Incomplete listing-page leads stay in the browser preview until a
                    # detail adapter resolves the company and JD.
                    skipped += 1
                    continue
                opportunity = JobOpportunity(
                    opportunity_id=fallback_id,
                    company_name=listing.company_name,
                    job_title=listing.job_title,
                )
            previous_listing_status = opportunity.listing_status
            opportunity.company_name = listing.company_name or opportunity.company_name
            opportunity.job_title = listing.job_title or opportunity.job_title
            if listing.company_url.strip():
                try:
                    identity_key, identity_source = normalize_company_identity(
                        listing.company_url,
                        "platform_company_url",
                    )
                except ValueError:
                    # A malformed optional company link must never become a shared
                    # identity or prevent the otherwise valid job from importing.
                    pass
                else:
                    opportunity.company_identity_key = identity_key
                    opportunity.company_identity_source = identity_source
            opportunity.city = listing.city or opportunity.city
            opportunity.salary_text = listing.salary_text or opportunity.salary_text
            opportunity.source = listing.source or opportunity.source
            opportunity.source_url = listing.detail_url or opportunity.source_url
            if listing.raw_metadata.get("passive_extension_snapshot") is True:
                opportunity.field_provenance = dict(opportunity.field_provenance)
                opportunity.field_provenance["source_url"] = {
                    "source": "boss_browser_companion",
                    "observedAt": listing.captured_at,
                    "userOpenedSnapshot": True,
                    "bridgeEventId": listing.raw_metadata.get("bridge_event_id"),
                }
            if (
                listing.raw_metadata.get("campaign_bound_exact_target_snapshot")
                is True
            ):
                opportunity.field_provenance = dict(opportunity.field_provenance)
                opportunity.field_provenance["source_url"] = {
                    "source": "boss_campaign_exact_target_verification",
                    "observedAt": listing.captured_at,
                    "userOpenedSnapshot": False,
                    "campaignBoundExactTargetSnapshot": True,
                    "campaignId": str(
                        listing.raw_metadata.get("campaign_id", "")
                    ),
                }
            opportunity.source_title = (
                listing.source_page_title or opportunity.source_title
            )
            opportunity.source_external_id = listing.external_id
            if listing.raw_metadata.get("passive_manual_intake") is True:
                provenance = {
                    "source": "passive_user_supplied",
                    "originKind": str(
                        listing.raw_metadata.get("origin_kind", "")
                    ),
                    "observedAt": listing.captured_at,
                    "networkAccessPerformed": False,
                }
                opportunity.field_provenance = dict(opportunity.field_provenance)
                for field_name, field_value in (
                    ("company_name", listing.company_name),
                    ("job_title", listing.job_title),
                    ("source_url", listing.detail_url),
                    ("jd_text", listing.jd_text),
                ):
                    if field_value.strip():
                        opportunity.field_provenance[field_name] = dict(provenance)
            opportunity.published_at = listing.published_at or opportunity.published_at
            opportunity.captured_at = listing.captured_at or opportunity.captured_at
            opportunity.last_verified_at = listing.captured_at or opportunity.last_verified_at
            should_replace_listing_status = (
                is_new
                or status_decision.terminal
                or effective_listing_status == ACTIVE_PUBLIC
                or not is_terminal_listing_status(previous_listing_status)
                and previous_listing_status != ACTIVE_PUBLIC
            )
            if should_replace_listing_status:
                opportunity.listing_status = effective_listing_status
                opportunity.listing_status_reason = (
                    listing.listing_status_reason or status_decision.reason
                )
                opportunity.listing_status_observed_at = (
                    listing.listing_status_observed_at
                    or listing.captured_at
                    or utc_now_iso()
                )
                opportunity.listing_status_source = (
                    listing.listing_status_source
                    or status_decision.evidence_kind
                )
                opportunity.field_provenance = dict(opportunity.field_provenance)
                opportunity.field_provenance["listing_status"] = {
                    "source": opportunity.listing_status_source,
                    "observedAt": opportunity.listing_status_observed_at,
                    "reason": opportunity.listing_status_reason,
                }
                if status_decision.terminal:
                    opportunity.expires_at = (
                        opportunity.listing_status_observed_at or utc_now_iso()
                    )
                elif effective_listing_status == ACTIVE_PUBLIC:
                    opportunity.expires_at = ""
            opportunity.recruiter_name = (
                listing.recruiter_name or opportunity.recruiter_name
            )
            activity_text = extract_recruiter_activity_text(
                listing.recruiter_activity_text
                or listing.raw_metadata.get("recruiter_activity_text", "")
            )
            activity_observed_at = (
                listing.recruiter_activity_observed_at
                or listing.captured_at
            )
            if (
                activity_text
                and activity_observation_is_newer(
                    activity_observed_at,
                    opportunity.recruiter_activity_observed_at,
                )
            ):
                opportunity.recruiter_activity_text = activity_text
                opportunity.recruiter_activity_observed_at = activity_observed_at
                opportunity.recruiter_activity_source = (
                    listing.recruiter_activity_source
                    or opportunity.recruiter_activity_source
                    or "job_listing"
                )
            if direction_id:
                direction_pairs = dict(
                    zip(
                        opportunity.search_direction_ids,
                        opportunity.search_directions,
                        strict=True,
                    )
                )
                direction_pairs[direction_id] = direction_label
                opportunity.search_direction_ids = list(direction_pairs)
                opportunity.search_directions = list(direction_pairs.values())
            if discovery_keyword.strip():
                opportunity.discovery_keywords = list(
                    dict.fromkeys(
                        [
                            *opportunity.discovery_keywords,
                            discovery_keyword.strip(),
                        ]
                    )
                )
            if discovery_task_id.strip():
                opportunity.discovery_task_ids = list(
                    dict.fromkeys(
                        [
                            *opportunity.discovery_task_ids,
                            discovery_task_id.strip(),
                        ]
                    )
                )
            opportunity.jd_text = listing.jd_text or opportunity.jd_text
            opportunity.employment_type = (
                normalize_employment_type(
                    listing.employment_type or opportunity.employment_type
                )
                or infer_employment_type(opportunity)
            )
            if listing.raw_metadata.get("industry") and not opportunity.industry_outlook:
                opportunity.industry_outlook = str(listing.raw_metadata["industry"])
            if listing.evidence_path:
                evidence_note = f"采集证据：{listing.evidence_path}"
                if evidence_note not in opportunity.research_sources:
                    opportunity.research_sources = "\n".join(
                        value
                        for value in (opportunity.research_sources, evidence_note)
                        if value
                    )
            if (
                listing.source_page_url.strip()
                and listing.source_page_url.casefold() != listing.detail_url.casefold()
            ):
                source_label = listing.source_page_title.strip() or "公开招聘交叉来源"
                source_note = f"{source_label}: {listing.source_page_url}"
                if source_note not in opportunity.research_sources:
                    opportunity.research_sources = "\n".join(
                        value
                        for value in (opportunity.research_sources, source_note)
                        if value
                    )
            requirements = (
                extract_job_requirements(opportunity)
                if opportunity.jd_text.strip()
                else []
            )
            responsibilities = [
                item.requirement_text
                for item in requirements
                if item.category == "responsibility"
            ]
            if responsibilities:
                opportunity.role_responsibilities = "\n".join(responsibilities[:20])
            changed = self.repository.upsert_opportunity(opportunity)
            if is_new:
                created += 1
            elif changed:
                updated += 1
            if status_decision.terminal:
                rejected_terminal += 1
                self.repository.replace_job_requirements(
                    opportunity.opportunity_id,
                    [],
                    source_kind="jd",
                )
                self.repository.delete_assessment(opportunity.opportunity_id)
                identifiers.append(opportunity.opportunity_id)
                if has_source_identity:
                    by_source_key[source_key] = opportunity
                if listing.detail_url.strip():
                    by_url[listing.detail_url.casefold()] = opportunity
                by_opportunity_id[opportunity.opportunity_id] = opportunity
                continue
            if not changed:
                identifiers.append(opportunity.opportunity_id)
                if has_source_identity:
                    by_source_key[source_key] = opportunity
                if listing.detail_url.strip():
                    by_url[listing.detail_url.casefold()] = opportunity
                by_opportunity_id[opportunity.opportunity_id] = opportunity
                continue
            if opportunity.data_quality_state == "qualified":
                self.repository.replace_job_requirements(
                    opportunity.opportunity_id,
                    requirements,
                    source_kind="jd",
                )
                assessment = analyze_opportunity(
                    profile,
                    opportunity,
                    settings,
                    candidate_evidence=candidate_evidence,
                )
                self.repository.save_assessment(assessment)
            else:
                self.repository.replace_job_requirements(
                    opportunity.opportunity_id,
                    [],
                    source_kind="jd",
                )
                self.repository.delete_assessment(opportunity.opportunity_id)
            identifiers.append(opportunity.opportunity_id)
            if has_source_identity:
                by_source_key[source_key] = opportunity
            if listing.detail_url.strip():
                by_url[listing.detail_url.casefold()] = opportunity
            by_opportunity_id[opportunity.opportunity_id] = opportunity
        return JobImportResult(
            created=created,
            updated=updated,
            skipped=skipped,
            opportunity_ids=tuple(identifiers),
            rejected_terminal=rejected_terminal,
        )
