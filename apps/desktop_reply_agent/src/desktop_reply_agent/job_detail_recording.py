from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from typing import Any
from urllib.parse import urlparse

from .candidate_location_models import (
    AdministrativeDivisionRef,
    OpportunityLocation,
)
from .candidate_location_repository import CandidateLocationRepository
from .career_models import opportunity_source_fingerprint, utc_now_iso
from .career_store import CareerRepository


SOURCE_TYPES = {
    "recruitment_platform",
    "company_official",
    "public_web",
    "manual",
}
MAX_JD_CHARACTERS = 100_000
MAX_RESPONSIBILITY_CHARACTERS = 40_000


def _normalize_timestamp(value: str) -> str:
    normalized = value.strip() or utc_now_iso()
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("岗位详情采集时间必须是ISO 8601时间") from exc
    if parsed.tzinfo is None:
        raise ValueError("岗位详情采集时间必须包含时区")
    return parsed.astimezone(timezone.utc).isoformat()


def _normalize_source_url(value: str) -> str:
    normalized = value.strip()
    parsed = urlparse(normalized)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or len(normalized) > 2048
    ):
        raise ValueError("岗位详情来源必须是有效的HTTP或HTTPS链接")
    return normalized


def _value_hash(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


class JobDetailRecordingService:
    """Safely replace mutable job-detail fields without touching job identity."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def record(
        self,
        *,
        opportunity_id: str,
        jd_text: str,
        role_responsibilities: str,
        source_url: str,
        source_title: str,
        captured_at: str = "",
        source_type: str = "recruitment_platform",
        collector: str = "codex",
        location: dict[str, Any] | None = None,
    ) -> dict[str, object]:
        opportunity = self.repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise ValueError("岗位不存在")

        normalized_jd = jd_text.strip()
        normalized_responsibilities = role_responsibilities.strip()
        if not normalized_jd:
            raise ValueError("岗位详情正文不能为空")
        if len(normalized_jd) > MAX_JD_CHARACTERS:
            raise ValueError(f"岗位详情正文不能超过{MAX_JD_CHARACTERS}字")
        if len(normalized_responsibilities) > MAX_RESPONSIBILITY_CHARACTERS:
            raise ValueError(
                f"岗位职责不能超过{MAX_RESPONSIBILITY_CHARACTERS}字"
            )
        normalized_url = _normalize_source_url(source_url)
        normalized_title = " ".join(source_title.split())
        if not normalized_title:
            raise ValueError("岗位详情来源标题不能为空")
        if len(normalized_title) > 300:
            raise ValueError("岗位详情来源标题不能超过300字")
        normalized_source_type = source_type.strip()
        if normalized_source_type not in SOURCE_TYPES:
            raise ValueError(
                "岗位详情来源类型必须为：" + "、".join(sorted(SOURCE_TYPES))
            )
        normalized_collector = collector.strip()
        if normalized_collector not in {"codex", "browser_companion", "user"}:
            raise ValueError("岗位详情采集者无效")
        captured = _normalize_timestamp(captured_at)
        recorded_at = utc_now_iso()

        pending_location: OpportunityLocation | None = None
        if location is not None:
            coordinates = location.get("coordinates")
            if coordinates is not None and not isinstance(coordinates, dict):
                raise ValueError("岗位地址coordinates必须是对象")
            pending_location = OpportunityLocation(
                opportunity_id=opportunity.opportunity_id,
                raw_text=str(
                    location.get("rawText", location.get("raw_text", ""))
                ),
                source_type=normalized_source_type,
                source_reference=normalized_url,
                country=AdministrativeDivisionRef.from_dict(
                    location.get("country")
                ),
                province=AdministrativeDivisionRef.from_dict(
                    location.get("province")
                ),
                city=AdministrativeDivisionRef.from_dict(location.get("city")),
                district=AdministrativeDivisionRef.from_dict(
                    location.get("district")
                ),
                county=AdministrativeDivisionRef.from_dict(
                    location.get("county")
                ),
                structured_precision=str(
                    location.get(
                        "structuredPrecision",
                        location.get("structured_precision", "unknown"),
                    )
                ),
                address_sufficient_for_routing=bool(
                    location.get(
                        "addressSufficientForRouting",
                        location.get("address_sufficient_for_routing", False),
                    )
                ),
                latitude=(coordinates or {}).get("latitude"),
                longitude=(coordinates or {}).get("longitude"),
                actor=normalized_collector,
            )
            pending_location.validate()

        old_source_fingerprint = opportunity_source_fingerprint(opportunity)
        previous_requirement_count = len(
            self.repository.list_job_requirements(opportunity.opportunity_id)
        )
        had_assessment = self.repository.get_assessment(opportunity.opportunity_id) is not None
        drafts = self.repository.list_application_drafts(opportunity.opportunity_id)

        # Identity fields (company_name, job_title, opportunity_id and external
        # id) are intentionally absent from this method's input contract.
        opportunity.jd_text = normalized_jd
        opportunity.role_responsibilities = normalized_responsibilities
        opportunity.source_url = normalized_url
        opportunity.source_title = normalized_title
        opportunity.captured_at = captured
        opportunity.last_verified_at = captured
        provenance = dict(opportunity.field_provenance)
        provenance_base = {
            "source_url": normalized_url,
            "source_title": normalized_title,
            "captured_at": captured,
            "source_type": normalized_source_type,
            "collector": normalized_collector,
            "recorded_at": recorded_at,
        }
        for field_name, value in (
            ("jd_text", normalized_jd),
            ("role_responsibilities", normalized_responsibilities),
            ("source_url", normalized_url),
            ("source_title", normalized_title),
            ("captured_at", captured),
        ):
            provenance[field_name] = {
                **provenance_base,
                "value_hash": _value_hash(value),
            }
        opportunity.field_provenance = provenance
        self.repository.upsert_opportunity(opportunity)

        recorded_location: OpportunityLocation | None = None
        if pending_location is not None:
            location_repository = CandidateLocationRepository(self.repository)
            current_location = location_repository.get_opportunity_location(
                opportunity.opportunity_id
            )
            recorded_location = location_repository.save_opportunity_location(
                pending_location,
                expected_version=(
                    current_location.version if current_location is not None else 0
                ),
            )

        updated = self.repository.get_opportunity(opportunity.opportunity_id)
        if updated is None:  # pragma: no cover - defensive persistence guard
            raise RuntimeError("岗位详情保存后回读失败")
        new_source_fingerprint = opportunity_source_fingerprint(updated)

        # Requirements and analysis are derived from the previous JD. Clearing
        # them makes the deterministic workflow request fresh derivation.
        self.repository.replace_job_requirements(
            updated.opportunity_id,
            [],
            source_kind="jd",
        )
        self.repository.delete_assessment(updated.opportunity_id)
        invalidated_approvals = sum(
            1
            for draft in drafts
            if draft.status == "approved"
            and draft.approved_source_fingerprint != new_source_fingerprint
        )
        detail_changed = old_source_fingerprint != new_source_fingerprint
        self.repository.add_event(
            updated.opportunity_id,
            "job_detail_recorded",
            (
                f"记录岗位详情：{normalized_title}；质量={updated.data_quality_state}；"
                f"详情变更={'是' if detail_changed else '否'}"
            ),
        )
        return {
            "opportunityId": updated.opportunity_id,
            "companyName": updated.company_name,
            "jobTitle": updated.job_title,
            "jdCharacters": len(updated.jd_text),
            "responsibilityCharacters": len(updated.role_responsibilities),
            "sourceUrl": updated.source_url,
            "sourceTitle": updated.source_title,
            "capturedAt": updated.captured_at,
            "dataQualityState": updated.data_quality_state,
            "rankEligible": updated.data_quality_state == "qualified",
            "fieldProvenance": {
                field_name: updated.field_provenance[field_name]
                for field_name in (
                    "jd_text",
                    "role_responsibilities",
                    "source_url",
                    "source_title",
                    "captured_at",
                )
            },
            "identityFieldsChanged": False,
            "detailChanged": detail_changed,
            "invalidated": {
                "assessment": had_assessment,
                "requirements": previous_requirement_count,
                "approvals": invalidated_approvals,
            },
            "nextStep": "同步结构化岗位要求并重新生成岗位分析",
            "liveExternalWritesEnabled": False,
            "opportunityLocation": (
                recorded_location.to_public_dict() if recorded_location else None
            ),
        }
