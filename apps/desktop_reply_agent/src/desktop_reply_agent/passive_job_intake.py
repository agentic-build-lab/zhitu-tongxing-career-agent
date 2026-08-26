"""Local-only intake and pipeline projection for user-supplied job evidence."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit

from .candidate_communication_repository import CandidateCommunicationRepository
from .candidate_evidence import CandidateEvidenceService
from .career_store import CareerRepository
from .job_import_service import JobImportService
from .job_listing_status import NEEDS_LIVE_VERIFICATION
from .job_source_adapter import BrowserJobListing
from .resume_studio import ResumeStudioService


PASSIVE_JOB_INTAKE_CONTRACT = "passive_job_intake_v1"
PASSIVE_ORIGIN_KINDS = frozenset(
    {"public_url", "user_pasted_jd", "screenshot_ocr"}
)


def _text(
    value: object,
    *,
    label: str,
    maximum: int,
    minimum: int = 0,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是字符串")
    normalized = value.strip()
    if len(normalized) < minimum:
        raise ValueError(f"{label}至少需要{minimum}个字符")
    if len(normalized) > maximum:
        raise ValueError(f"{label}超过长度上限")
    return normalized


def _source_url(value: object, *, required: bool) -> str:
    normalized = _text(value, label="来源链接", maximum=2_048)
    if not normalized:
        if required:
            raise ValueError("公开链接导入必须提供来源链接")
        return ""
    parsed = urlsplit(normalized)
    if (
        parsed.scheme.casefold() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError("来源链接必须是不含凭据的 HTTP(S) URL")
    return urlunsplit(
        (parsed.scheme.casefold(), parsed.netloc, parsed.path, parsed.query, "")
    )


class PassiveJobIntakeService:
    """Import supplied JD evidence without fetching the supplied URL."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def pipeline(self, opportunity_id: str) -> dict[str, Any]:
        opportunity = self.repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise KeyError("opportunity not found")
        requirements = self.repository.list_job_requirements(opportunity.opportunity_id)
        research = self.repository.list_research_evidence_context(
            opportunity.opportunity_id
        )
        application_drafts = self.repository.list_application_drafts(
            opportunity.opportunity_id
        )
        candidate_snapshot = CandidateEvidenceService(
            self.repository
        ).confirmed_snapshot(purpose="analysis")
        confirmed_claims = candidate_snapshot.get("claims", [])
        if not isinstance(confirmed_claims, list):
            confirmed_claims = []
        resume_documents = [
            item
            for item in ResumeStudioService(self.repository).repository.list_documents()
            if item.opportunity_id == opportunity.opportunity_id
        ]
        communication_drafts = [
            item
            for item in CandidateCommunicationRepository(
                self.repository
            ).list_recent_drafts(limit=100)
            if item.opportunity_id == opportunity.opportunity_id
        ]
        stages = [
            {
                "key": "job_intake",
                "label": "岗位证据导入",
                "state": "ready",
                "count": 1,
                "nextAction": "核对公司、岗位名称、JD与来源",
            },
            {
                "key": "requirements",
                "label": "岗位要求结构化",
                "state": "ready" if requirements else "needs_input",
                "count": len(requirements),
                "nextAction": "补充更完整JD" if not requirements else "复核硬门槛与职责",
            },
            {
                "key": "company_research",
                "label": "公共来源企业研究",
                "state": "ready" if research else "needs_research",
                "count": len(research),
                "nextAction": (
                    "复核来源与时效"
                    if research
                    else "从官网、监管披露或可信媒体记录带URL的原子证据"
                ),
            },
            {
                "key": "candidate_evidence",
                "label": "候选人事实证据",
                "state": "ready" if confirmed_claims else "needs_confirmation",
                "count": len(confirmed_claims),
                "nextAction": "仅确认本人真实经历；JD不能补写候选人事实",
            },
            {
                "key": "application_draft",
                "label": "投递材料草稿",
                "state": "ready" if application_drafts else "not_created",
                "count": len(application_drafts),
                "nextAction": "在岗位工作区生成事实绑定的申请草稿",
            },
            {
                "key": "resume_variant",
                "label": "岗位定制简历",
                "state": "ready" if resume_documents else "not_created",
                "count": len(resume_documents),
                "nextAction": "从已确认候选人事实创建岗位变体并做A4审计",
            },
            {
                "key": "communication_draft",
                "label": "差异化沟通草稿",
                "state": "ready" if communication_drafts else "not_created",
                "count": len(communication_drafts),
                "nextAction": "引用候选人原子声明与带URL企业证据生成本地草稿",
            },
        ]
        return {
            "opportunityId": opportunity.opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "dataQualityState": opportunity.data_quality_state,
            "listingStatus": opportunity.listing_status,
            "sourceUrlStoredOnly": bool(opportunity.source_url),
            "stages": stages,
            "externalWrite": False,
            "networkAccessPerformed": False,
            "bossNavigationPerformed": False,
        }

    def import_job(self, raw_payload: object) -> dict[str, Any]:
        if not isinstance(raw_payload, Mapping):
            raise ValueError("岗位导入请求必须是对象")
        payload = {str(key): value for key, value in raw_payload.items()}
        allowed = {
            "originKind",
            "companyName",
            "jobTitle",
            "city",
            "salaryText",
            "employmentType",
            "sourceUrl",
            "sourceTitle",
            "jdText",
        }
        if set(payload) - allowed:
            raise ValueError("岗位导入请求包含未知字段")
        origin = _text(
            payload.get("originKind", ""),
            label="导入来源类型",
            maximum=40,
            minimum=1,
        )
        if origin not in PASSIVE_ORIGIN_KINDS:
            raise ValueError("导入来源类型无效")
        company_name = _text(
            payload.get("companyName", ""),
            label="公司名称",
            maximum=200,
            minimum=1,
        )
        job_title = _text(
            payload.get("jobTitle", ""),
            label="岗位名称",
            maximum=200,
            minimum=1,
        )
        jd_text = _text(
            payload.get("jdText", ""),
            label="JD文本",
            maximum=100_000,
            minimum=80,
        )
        source_url = _source_url(
            payload.get("sourceUrl", ""),
            required=origin == "public_url",
        )
        source_labels = {
            "public_url": "用户提供的公开岗位链接（未抓取）",
            "user_pasted_jd": "用户粘贴JD",
            "screenshot_ocr": "用户提供的岗位截图OCR",
        }
        captured_at = datetime.now(timezone.utc).isoformat()
        material = "|".join(
            (origin, source_url, company_name, job_title, jd_text)
        )
        listing = BrowserJobListing(
            external_id=f"passive_{sha256(material.encode('utf-8')).hexdigest()[:24]}",
            source=source_labels[origin],
            company_name=company_name,
            job_title=job_title,
            city=_text(payload.get("city", ""), label="城市", maximum=120),
            salary_text=_text(
                payload.get("salaryText", ""), label="薪资", maximum=120
            ),
            detail_url=source_url,
            jd_text=jd_text,
            employment_type=_text(
                payload.get("employmentType", ""),
                label="用工类型",
                maximum=80,
            ),
            source_page_url=source_url,
            source_page_title=(
                _text(
                    payload.get("sourceTitle", ""),
                    label="来源标题",
                    maximum=300,
                )
                or f"{company_name}｜{job_title}"
            ),
            captured_at=captured_at,
            listing_status=NEEDS_LIVE_VERIFICATION,
            listing_status_reason=(
                "用户提供的被动证据；系统未访问招聘平台核验在招状态"
            ),
            listing_status_observed_at=captured_at,
            listing_status_source="passive_user_supplied",
            raw_metadata={
                "passive_manual_intake": True,
                "origin_kind": origin,
                "network_access_performed": False,
                "source_url_stored_only": bool(source_url),
            },
        )
        imported = JobImportService(self.repository).import_listings([listing])
        if not imported.opportunity_ids:
            raise ValueError("岗位证据未能导入")
        opportunity_id = imported.opportunity_ids[0]
        return {
            "contractVersion": PASSIVE_JOB_INTAKE_CONTRACT,
            "created": imported.created,
            "updated": imported.updated,
            "skipped": imported.skipped,
            "pipeline": self.pipeline(opportunity_id),
            "externalWrite": False,
            "networkAccessPerformed": False,
            "bossNavigationPerformed": False,
        }
