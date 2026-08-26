from __future__ import annotations

import asyncio
from hashlib import sha256
import json
from typing import Any

import httpx
import pytest

from career_agent_api.api_models import OfferDocumentProposalRequest
from career_agent_api.http_application import create_http_application
from career_agent_api.runtime_config import CareerAgentApiSettings
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    CandidateProfile,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.job_requirement_ledger import (
    JobRequirementLedgerService,
)
from desktop_reply_agent.opportunity_assessment_refresh import (
    OpportunityAssessmentRefreshService,
)
from desktop_reply_agent.source_document_models import (
    SourceDocument,
    SourceDocumentSegment,
    semantic_fingerprint,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


ACCESS_TOKEN = "test_access_token_with_more_than_24_characters"


def test_offer_document_request_rejects_non_finite_number() -> None:
    with pytest.raises(ValueError, match="NaN或Infinity"):
        OfferDocumentProposalRequest.model_validate(
            {
                "expected_document_fingerprint": "a" * 64,
                "claims": [
                    {
                        "term_code": "weekly_hours_min",
                        "value": float("nan"),
                        "segment_id": "segment_a",
                        "source_excerpt": "每周工时",
                    }
                ],
            }
        )


def _application(tmp_path):
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    profile = CandidateProfile(
        education="全日制本科",
        major="自动化",
        target_roles=["AI Agent应用开发工程师"],
        preferred_cities=["北京"],
        skills=["Python", "AI Agent", "FastAPI"],
        projects="AI Career Agent：实现岗位解析、任务队列、工具调用、权限和审计。",
        career_goal="从事AI Agent应用与自动化工作流工程。",
    )
    repository.save_profile(profile)
    opportunity = JobOpportunity(
        opportunity_id="job_agent_api",
        company_name="示例智能科技",
        job_title="AI Agent应用工程师",
        city="北京",
        salary_text="15-25K",
        employment_type="全职",
        jd_text=(
            "负责企业AI Agent与自动化工作流开发，使用Python和FastAPI建设工具接口，"
            "实现RAG知识库、模型工具调用、任务状态管理、质量评测与Docker部署。"
            "要求具备良好的工程意识、测试习惯和跨团队沟通能力，有完整项目经验优先。"
        ),
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(
        analyze_opportunity(
            profile,
            opportunity,
            repository.load_scoring_settings(),
        )
    )
    settings = CareerAgentApiSettings(
        career_database_path=database_path,
        access_token=ACCESS_TOKEN,
    )
    return create_http_application(settings=settings), repository


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {ACCESS_TOKEN}"}


def _save_source_document(
    repository: CareerRepository,
    *,
    document_id: str,
    document_kind: str,
    owner_type: str,
    owner_id: str,
    text: str,
    granted: bool,
) -> tuple[SourceDocument, SourceDocumentSegment]:
    segment = SourceDocumentSegment(
        segment_id=f"{document_id}_segment_1",
        document_id=document_id,
        ordinal=1,
        locator={
            "kind": "paragraph",
            "paragraph": 1,
            "source_path": "C:/private/should_never_leave_api.txt",
        },
        heading="本地资料",
        text=text,
    ).with_hashes()
    document = SourceDocument(
        document_id=document_id,
        document_kind=document_kind,
        owner_type=owner_type,
        owner_id=owner_id,
        display_name=f"{document_id}.md",
        file_suffix=".md",
        source_path=f"C:/private/{document_id}.md",
        file_sha256=semantic_fingerprint(
            {"documentId": document_id, "text": segment.text}
        ),
        text_sha256=sha256(segment.text.encode("utf-8")).hexdigest(),
        byte_size=len(segment.text.encode("utf-8")),
        extracted_characters=len(segment.text),
        segment_count=1,
        extraction_method="api_test",
        extractor_version="1",
        extraction_status="extracted",
        codex_access_granted=granted,
    )
    saved, segments, _created = SourceDocumentRepository(repository).save_import(
        document,
        [segment],
    )
    return saved, segments[0]


def _request(
    application,
    method: str,
    url: str,
    **kwargs: Any,
) -> httpx.Response:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://career-agent.local",
        ) as client:
            return await client.request(method, url, **kwargs)

    return asyncio.run(send())


def test_health_is_public_but_career_data_requires_token(tmp_path) -> None:
    application, _ = _application(tmp_path)

    health = _request(application, "GET", "/healthz")
    unauthorized = _request(application, "GET", "/api/v1/profile")
    authorized = _request(
        application,
        "GET",
        "/api/v1/profile",
        headers=_headers(),
    )

    assert health.status_code == 200
    assert health.json()["data"]["loopbackOnly"] is True
    assert unauthorized.status_code == 401
    assert authorized.status_code == 200
    assert authorized.json()["data"]["major"] == "自动化"
    assert authorized.headers["cache-control"] == "no-store"


def test_jobs_and_learning_gaps_are_available_without_external_write(tmp_path) -> None:
    application, _ = _application(tmp_path)

    jobs = _request(
        application,
        "GET",
        "/api/v1/jobs",
        params={"query": "Agent"},
        headers=_headers(),
    )
    detail = _request(
        application,
        "GET",
        "/api/v1/jobs/job_agent_api",
        headers=_headers(),
    )
    gaps = _request(
        application,
        "GET",
        "/api/v1/requirements/learning-gaps",
        headers=_headers(),
    )
    hr_requirements = _request(
        application,
        "POST",
        "/api/v1/opportunities/job_agent_api/requirements/hr-message",
        headers=_headers(),
        json={"message_text": "HR补充：需要熟悉Kubernetes并能接受少量出差。"},
    )
    status = _request(
        application,
        "GET",
        "/api/v1/status",
        headers=_headers(),
    )

    assert jobs.status_code == 200
    assert jobs.json()["data"][0]["opportunityId"] == "job_agent_api"
    assert detail.json()["data"]["opportunity"]["company_name"] == "示例智能科技"
    assert gaps.status_code == 200
    assert hr_requirements.status_code == 200
    assert (
        hr_requirements.json()["data"]["newRequirementCount"] >= 2
    )
    assert status.json()["data"]["liveExternalWritesEnabled"] is False
    assert status.json()["data"]["capabilities"]["sendMessages"] is False
    assert status.json()["data"]["capabilities"]["submitApplications"] is False


def test_requirement_intelligence_v2_endpoints_are_authenticated_and_bounded(
    tmp_path,
) -> None:
    application, repository = _application(tmp_path)
    JobRequirementLedgerService(repository).sync_opportunity("job_agent_api")

    unauthorized = _request(
        application,
        "GET",
        "/api/v1/jobs/job_agent_api/requirement-intelligence",
    )
    workspace = _request(
        application,
        "GET",
        "/api/v1/jobs/job_agent_api/requirement-intelligence",
        params={"market_limit": 5},
        headers=_headers(),
    )
    market = _request(
        application,
        "GET",
        "/api/v1/requirements/intelligence/market",
        params={"limit": 1},
        headers=_headers(),
    )
    missing = _request(
        application,
        "GET",
        "/api/v1/jobs/missing/requirement-intelligence",
        headers=_headers(),
    )
    invalid_limit = _request(
        application,
        "GET",
        "/api/v1/requirements/intelligence/market",
        params={"limit": 201},
        headers=_headers(),
    )

    assert unauthorized.status_code == 401
    assert workspace.status_code == 200
    workspace_body = workspace.json()
    assert workspace_body["ok"] is True
    assert workspace_body["data"]["contractVersion"] == "2.0"
    assert workspace_body["data"]["safety"] == {
        "readOnly": True,
        "externalSearch": False,
        "externalWrite": False,
        "learningPlansAutoActivated": False,
        "hardConstraintsNeverBecomeLearningTasks": True,
        "companyNameDeduplicationAllowed": False,
    }
    assert workspace_body["meta"]["liveExternalWritesEnabled"] is False
    assert market.status_code == 200
    market_data = market.json()["data"]
    assert len(market_data["statistics"]) <= 1
    assert market_data["coverage"]["returnedSignalCount"] <= 1
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    assert invalid_limit.status_code == 422
    assert invalid_limit.json()["error"]["code"] == "validation_error"


def test_decision_dossier_endpoint_is_authenticated_and_read_only(tmp_path) -> None:
    application, repository = _application(tmp_path)
    before = {
        "work": len(repository.list_codex_work_items(limit=100)),
        "drafts": len(repository.list_application_drafts("job_agent_api")),
    }

    unauthorized = _request(
        application,
        "GET",
        "/api/v1/jobs/job_agent_api/decision-dossier",
    )
    response = _request(
        application,
        "GET",
        "/api/v1/jobs/job_agent_api/decision-dossier",
        headers=_headers(),
    )

    assert unauthorized.status_code == 401
    assert response.status_code == 200
    dossier = response.json()["data"]
    assert dossier["dossierFingerprint"]
    assert dossier["safety"]["readOnly"] is True
    assert dossier["safety"]["liveExternalWritesEnabled"] is False
    assert before == {
        "work": len(repository.list_codex_work_items(limit=100)),
        "drafts": len(repository.list_application_drafts("job_agent_api")),
    }


def test_structured_job_query_and_private_decision_workspace_are_authenticated(
    tmp_path,
) -> None:
    application, repository = _application(tmp_path)
    profile = repository.load_profile()
    profile.personal_constraints = "仅用于本地已认证决策工作区"
    profile.salary_min_k = 15
    repository.save_profile(profile)

    unauthorized = _request(
        application,
        "POST",
        "/api/v1/jobs/query",
        json={"filters": {}},
    )
    query = _request(
        application,
        "POST",
        "/api/v1/jobs/query",
        headers=_headers(),
        json={
            "filters": {
                "monthlySalaryLowKMin": 15,
                "unknownPolicy": "exclude",
            },
            "sort": [
                {
                    "field": "fixedAnnualCashLowWan",
                    "direction": "desc",
                    "unknowns": "last",
                }
            ],
        },
    )
    workspace = _request(
        application,
        "GET",
        "/api/v1/jobs/job_agent_api/decision-workspace",
        headers=_headers(),
    )

    assert unauthorized.status_code == 401
    assert query.status_code == 200
    item = query.json()["data"]["items"][0]
    assert item["opportunityId"] == "job_agent_api"
    assert item["preferenceJudgment"]["viewBasis"]["endpoint"].endswith(
        "/decision-workspace"
    )
    assert workspace.status_code == 200
    dossier = workspace.json()["data"]
    assert dossier["candidatePreferences"]["hardConstraints"][
        "personalConstraints"
    ] == "仅用于本地已认证决策工作区"
    assert dossier["stages"]["applicationStage"] == "discovered"
    assert dossier["nextAction"]["externalSideEffect"] is False


def test_saved_job_filter_preset_is_normalized_and_uses_version_cas(tmp_path) -> None:
    application, _repository = _application(tmp_path)
    payload = {
        "name": "北京 Agent",
        "filters": {
            "query": "Agent",
            "compensationComponentCodes": ["signing_bonus"],
            "compensationComponentStates": ["known", "missing"],
        },
        "sort": [
            {
                "field": "estimatedTotalAnnualIncomeLowWan",
                "direction": "desc",
                "unknowns": "last",
            }
        ],
        "profileId": "primary",
        "expectedVersion": 0,
    }

    created = _request(
        application,
        "PUT",
        "/api/v1/job-filter-presets/agent_cash",
        headers=_headers(),
        json=payload,
    )
    listed = _request(
        application,
        "GET",
        "/api/v1/job-filter-presets",
        headers=_headers(),
    )
    stale = _request(
        application,
        "PUT",
        "/api/v1/job-filter-presets/agent_cash",
        headers=_headers(),
        json={**payload, "expectedVersion": 0},
    )

    assert created.status_code == 200
    assert created.json()["data"]["version"] == 1
    assert listed.json()["data"][0]["presetId"] == "agent_cash"
    assert listed.json()["data"][0]["sort"][0]["unknowns"] == "last"
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "job_filter_preset_conflict"


def test_candidate_location_preferences_allow_first_fingerprint_cas_and_fix_actor_source(
    tmp_path,
) -> None:
    application, _repository = _application(tmp_path)
    snapshot = _request(
        application,
        "GET",
        "/api/v1/candidate/location-workspace",
        headers=_headers(),
    )
    fingerprints = snapshot.json()["data"]["fingerprints"]

    saved = _request(
        application,
        "PUT",
        "/api/v1/candidate/recruitment-process-preference",
        headers=_headers(),
        json={
            "profileId": "primary",
            "expectedFingerprint": fingerprints["recruitmentProcess"],
            "interviewModes": ["online", "onsite"],
            "maxInterviewRounds": 4,
            "acceptsWrittenTest": True,
            "writtenTestTypes": ["coding"],
            "takeHomeMaxMinutes": 120,
            "onsiteTravelWillingness": "local_only",
        },
    )
    spoofed = _request(
        application,
        "PUT",
        "/api/v1/candidate/recruitment-process-preference",
        headers=_headers(),
        json={
            "profileId": "primary",
            "expectedFingerprint": fingerprints["recruitmentProcess"],
            "interviewModes": ["online"],
            "actor": "codex",
            "source": "spoofed",
        },
    )
    stale = _request(
        application,
        "PUT",
        "/api/v1/candidate/recruitment-process-preference",
        headers=_headers(),
        json={
            "profileId": "primary",
            "expectedFingerprint": "",
            "interviewModes": ["online"],
        },
    )

    assert fingerprints["recruitmentProcess"] == ""
    assert saved.status_code == 200
    assert saved.json()["data"]["actor"] == "user"
    assert saved.json()["data"]["source"] == "local_api"
    assert spoofed.status_code == 422
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "candidate_location_conflict"


def test_commute_preference_and_preferred_region_use_public_strict_dtos(tmp_path) -> None:
    application, _repository = _application(tmp_path)
    initial = _request(
        application,
        "GET",
        "/api/v1/candidate/location-workspace",
        headers=_headers(),
    ).json()["data"]
    commute = _request(
        application,
        "PUT",
        "/api/v1/candidate/commute-preference",
        headers=_headers(),
        json={
            "profileId": "primary",
            "expectedFingerprint": initial["fingerprints"]["commute"],
            "nearbySearchEnabled": True,
            "maxOneWayMinutes": 60,
            "transportModes": ["public_transit", "walking"],
            "maxTransfers": 2,
            "onsiteDaysPerWeek": 3,
            "commuteWeight": 20,
        },
    )
    region = _request(
        application,
        "PUT",
        "/api/v1/candidate/preferred-regions/beijing",
        headers=_headers(),
        json={
            "profileId": "primary",
            "expectedVersion": 0,
            "expectedCollectionFingerprint": initial["fingerprints"][
                "preferredRegions"
            ],
            "country": {"code": "CN", "name": "中国"},
            "province": {"code": "110000", "name": "北京市"},
            "city": {
                "code": "110100",
                "name": "北京市",
                "catalogSource": "https://example.gov.cn/divisions",
                "catalogAsOf": "2026-08-01",
            },
            "priority": 90,
            "acceptsRemote": True,
        },
    )
    spoofed = _request(
        application,
        "PUT",
        "/api/v1/candidate/commute-preference",
        headers=_headers(),
        json={
            "profileId": "primary",
            "expectedFingerprint": initial["fingerprints"]["commute"],
            "actor": "codex",
        },
    )

    assert commute.status_code == 200
    assert commute.json()["data"]["actor"] == "user"
    assert commute.json()["data"]["source"] == "local_api"
    assert region.status_code == 200
    assert region.json()["data"]["city"] == {
        "code": "110100",
        "name": "北京市",
        "catalogSource": "https://example.gov.cn/divisions",
        "catalogAsOf": "2026-08-01",
    }
    assert region.json()["data"]["actor"] == "user"
    assert region.json()["data"]["source"] == "local_api"
    assert spoofed.status_code == 422


def test_private_location_write_never_echoes_value_and_can_be_purged(tmp_path) -> None:
    application, _repository = _application(tmp_path)
    initial = _request(
        application,
        "GET",
        "/api/v1/candidate/location-workspace",
        headers=_headers(),
    ).json()["data"]
    anchor = _request(
        application,
        "PUT",
        "/api/v1/candidate/location-anchors/home",
        headers=_headers(),
        json={
            "profileId": "primary",
            "expectedVersion": 0,
            "expectedCollectionFingerprint": initial["fingerprints"][
                "locationAnchors"
            ],
            "label": "常住地",
            "country": {"code": "CN", "name": "中国"},
            "province": {"code": "110000", "name": "北京市"},
            "city": {"code": "110100", "name": "北京市"},
            "savedPrecision": "city",
        },
    )
    authorization = _request(
        application,
        "POST",
        "/api/v1/candidate/location-storage-authorizations",
        headers=_headers(),
        json={
            "profileId": "primary",
            "maxPrecision": "exact",
            "purpose": "candidate_location_storage",
            "confirmed": True,
        },
    )
    authorization_id = authorization.json()["data"]["authorizationId"]
    exact_address = "北京市某私密测试地址 123 号"
    saved_private = _request(
        application,
        "PUT",
        "/api/v1/candidate/location-anchors/home/private-location",
        headers=_headers(),
        json={
            "storageAuthorizationId": authorization_id,
            "expectedAnchorVersion": anchor.json()["data"]["version"],
            "privateLocation": {
                "precision": "exact",
                "addressText": exact_address,
                "latitude": 39.9,
                "longitude": 116.4,
            },
        },
    )
    public_snapshot = _request(
        application,
        "GET",
        "/api/v1/candidate/location-workspace",
        headers=_headers(),
    )
    purged = _request(
        application,
        "POST",
        "/api/v1/candidate/location-anchors/home/private-location/purge",
        headers=_headers(),
        json={
            "storageAuthorizationId": authorization_id,
            "expectedAnchorVersion": saved_private.json()["data"]["version"],
        },
    )
    revoked = _request(
        application,
        "DELETE",
        f"/api/v1/candidate/location-storage-authorizations/{authorization_id}",
        headers=_headers(),
    )

    assert anchor.status_code == 200
    assert authorization.status_code == 200
    assert saved_private.status_code == 200
    assert saved_private.json()["data"]["hasPrivateLocation"] is True
    assert exact_address not in saved_private.text
    assert "39.9" not in saved_private.text
    assert exact_address not in public_snapshot.text
    assert public_snapshot.json()["data"]["privacy"]["exactLocationReturned"] is False
    assert purged.status_code == 200
    assert purged.json()["data"]["purged"] is True
    assert purged.json()["data"]["anchor"]["hasPrivateLocation"] is False
    assert revoked.status_code == 200
    assert revoked.json()["data"]["status"] == "revoked"


def test_one_time_commute_origin_is_exclusive_and_never_echoed(tmp_path) -> None:
    application, _repository = _application(tmp_path)
    saved_location = _request(
        application,
        "PUT",
        "/api/v1/jobs/job_agent_api/location",
        headers=_headers(),
        json={
            "expectedVersion": 1,
            "rawText": "北京市朝阳区某办公区",
            "sourceType": "jd",
            "sourceReference": "https://jobs.example.com/job_agent_api",
            "country": {"code": "CN", "name": "中国"},
            "province": {"code": "110000", "name": "北京市"},
            "city": {"code": "110100", "name": "北京市"},
            "county": {"code": "110105", "name": "朝阳区"},
            "structuredPrecision": "county",
            "addressSufficientForRouting": True,
            "latitude": 39.9,
            "longitude": 116.4,
        },
    )
    one_time_address = "只用于本次通勤测算的私密地址"
    assessment = _request(
        application,
        "POST",
        "/api/v1/jobs/job_agent_api/commute-assessments",
        headers=_headers(),
        json={
            "profileId": "primary",
            "transportMode": "public_transit",
            "useSavedOrigin": False,
            "oneTimeOrigin": {
                "precision": "exact",
                "addressText": one_time_address,
                "latitude": 39.8,
                "longitude": 116.3,
            },
        },
    )
    invalid_saved = _request(
        application,
        "POST",
        "/api/v1/jobs/job_agent_api/commute-assessments",
        headers=_headers(),
        json={
            "profileId": "primary",
            "transportMode": "public_transit",
            "useSavedOrigin": True,
            "anchorId": "",
        },
    )
    invalid_both = _request(
        application,
        "POST",
        "/api/v1/jobs/job_agent_api/commute-assessments",
        headers=_headers(),
        json={
            "profileId": "primary",
            "transportMode": "public_transit",
            "useSavedOrigin": True,
            "anchorId": "home",
            "oneTimeOrigin": {
                "precision": "exact",
                "addressText": one_time_address,
            },
        },
    )

    assert saved_location.status_code == 200
    assert assessment.status_code == 200
    result = assessment.json()["data"]
    assert result["state"] == "straight_line"
    assert result["oneWayMinutesRange"] is None
    assert result["straightLineKm"] is not None
    assert one_time_address not in assessment.text
    assert "39.8" not in assessment.text
    assert invalid_saved.status_code == 422
    assert invalid_both.status_code == 422


def test_route_authorization_is_explicit_but_no_network_provider_is_installed(
    tmp_path,
) -> None:
    application, _repository = _application(tmp_path)
    denied = _request(
        application,
        "POST",
        "/api/v1/candidate/route-authorizations",
        headers=_headers(),
        json={
            "profileId": "primary",
            "providerName": "future_provider",
            "maxPrecision": "exact",
            "confirmed": False,
        },
    )
    granted = _request(
        application,
        "POST",
        "/api/v1/candidate/route-authorizations",
        headers=_headers(),
        json={
            "profileId": "primary",
            "providerName": "future_provider",
            "maxPrecision": "exact",
            "singleUse": True,
            "confirmed": True,
        },
    )
    authorization_id = granted.json()["data"]["authorizationId"]
    revoked = _request(
        application,
        "DELETE",
        f"/api/v1/candidate/route-authorizations/{authorization_id}",
        headers=_headers(),
    )
    snapshot = _request(
        application,
        "GET",
        "/api/v1/candidate/location-workspace",
        headers=_headers(),
    )

    assert denied.status_code == 422
    assert granted.status_code == 200
    assert revoked.status_code == 200
    assert revoked.json()["data"]["status"] == "revoked"
    assert snapshot.json()["data"]["providerCapabilities"] == []


def test_job_detail_endpoint_preserves_identity_and_rejects_identity_fields(tmp_path) -> None:
    application, repository = _application(tmp_path)
    before = repository.get_opportunity("job_agent_api")
    assert before is not None
    payload = {
        "jd_text": (
                "负责AI Agent工作流、MCP工具、RAG检索、自动化评测和Docker部署，"
                "建设任务恢复、安全审计和人工审批能力，要求熟悉Python与FastAPI，"
                "能够用完整项目说明架构设计、故障恢复、质量评测和跨团队交付过程。"
            ),
        "role_responsibilities": "负责Agent工作流及工具接口。",
        "source_url": "https://careers.example.com/jobs/api-agent",
        "source_title": "企业招聘官网岗位详情",
        "captured_at": "2026-07-13T12:00:00+00:00",
        "source_type": "company_official",
    }

    saved = _request(
        application,
        "PUT",
        "/api/v1/jobs/job_agent_api/details",
        headers=_headers(),
        json=payload,
    )
    spoofed = _request(
        application,
        "PUT",
        "/api/v1/jobs/job_agent_api/details",
        headers=_headers(),
        json={**payload, "company_name": "恶意改名"},
    )

    after = repository.get_opportunity("job_agent_api")
    assert saved.status_code == 200
    assert saved.json()["data"]["dataQualityState"] == "qualified"
    assert saved.json()["data"]["identityFieldsChanged"] is False
    assert spoofed.status_code == 422
    assert after is not None
    assert after.company_name == before.company_name
    assert after.job_title == before.job_title
    assert after.source_title == "企业招聘官网岗位详情"


def test_codex_work_item_round_trip_is_audited(tmp_path) -> None:
    application, repository = _application(tmp_path)

    created = _request(
        application,
        "POST",
        "/api/v1/work-items",
        headers=_headers(),
        json={
            "work_type": "job_analysis",
            "opportunity_id": "job_agent_api",
            "priority": 80,
            "input_payload": {"focus": "匹配度与技能缺口"},
        },
    )
    work_item_id = created.json()["data"]["workItem"]["work_item_id"]
    claimed = _request(
        application,
        "POST",
        "/api/v1/work-items/claim",
        headers=_headers(),
        json={"lease_minutes": 30},
    )
    claim_token = claimed.json()["data"]["claimToken"]
    artifact = _request(
        application,
        "POST",
        f"/api/v1/work-items/{work_item_id}/artifacts",
        headers=_headers(),
        json={
            "claim_token": claim_token,
            "artifact_type": "job_analysis",
            "content_payload": {
                "summary": "岗位方向匹配，建议补齐RAG评测。",
                "evidenceIds": ["jd:job_agent_api"],
                "assessment": {
                    "total_score": 78,
                    "fit_score": 82,
                    "salary_score": 70,
                    "company_score": 72,
                    "competition_score": 76,
                    "long_term_score": 84,
                },
            },
        },
    )
    completed = _request(
        application,
        "POST",
        f"/api/v1/work-items/{work_item_id}/complete",
        headers=_headers(),
        json={
            "claim_token": claim_token,
            "result_payload": {"recommendation": "进入草稿准备"},
        },
    )

    assert created.status_code == 200
    assert claimed.json()["data"]["workItem"]["work_item_id"] == work_item_id
    assert artifact.status_code == 200
    assert artifact.json()["data"]["liveExternalWritesEnabled"] is False
    assert completed.json()["data"]["status"] == "completed"
    event_types = {
        event.event_type
        for event in repository.list_codex_audit_events(work_item_id=work_item_id)
    }
    assert {
        "work_enqueued",
        "work_claimed",
        "artifact_submitted",
        "work_completed",
    } <= event_types


def test_application_endpoint_creates_draft_only(tmp_path) -> None:
    application, repository = _application(tmp_path)
    research = CompanyResearchService(repository)
    for category, summary in (
        ("company_stage", "The official site confirms the operating stage."),
        ("industry_outlook", "The official site describes the target market."),
        ("risk", "The registry source was checked for disclosed risks."),
    ):
        research.record(
            opportunity_id="job_agent_api",
            category=category,
            source_url=f"https://company.example.com/{category}",
            source_title="Verified company source",
            summary=summary,
            confidence=90,
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    profile = repository.load_profile()
    opportunity = repository.get_opportunity("job_agent_api")
    assert opportunity is not None
    repository.save_assessment(
        analyze_opportunity(
            profile,
            opportunity,
            repository.load_scoring_settings(),
        )
    )

    response = _request(
        application,
        "POST",
        "/api/v1/jobs/job_agent_api/application-drafts",
        headers=_headers(),
    )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["status"] == "draft"
    assert payload["liveExecutionEnabled"] is False
    assert payload["message_draft"]


def test_unknown_request_fields_are_rejected_and_no_live_routes_exist(tmp_path) -> None:
    application, _ = _application(tmp_path)

    invalid = _request(
        application,
        "POST",
        "/api/v1/work-items",
        headers=_headers(),
        json={"work_type": "job_analysis", "unexpected": True},
    )
    openapi = _request(application, "GET", "/openapi.json").json()

    assert invalid.status_code == 422
    paths = set(openapi["paths"])
    security_schemes = openapi["components"]["securitySchemes"]
    assert not any("send" in path for path in paths)
    assert not any("submit-application" in path for path in paths)
    assert not any("approve" in path for path in paths)
    assert any(
        scheme.get("scheme") == "bearer"
        for scheme in security_schemes.values()
    )


def test_actor_spoofing_and_oversized_bodies_are_rejected(tmp_path) -> None:
    application, _ = _application(tmp_path)

    spoofed_actor = _request(
        application,
        "POST",
        "/api/v1/work-items",
        headers=_headers(),
        json={"work_type": "job_analysis", "actor": "user"},
    )
    oversized = _request(
        application,
        "POST",
        "/api/v1/work-items",
        headers={
            **_headers(),
            "Content-Type": "application/json",
        },
        content=b"x" * 1_048_577,
    )

    assert spoofed_actor.status_code == 422
    assert "user" not in spoofed_actor.text
    assert all(
        set(detail) == {"type", "location", "message"}
        for detail in spoofed_actor.json()["error"]["details"]
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "request_too_large"


def test_candidate_preference_draft_apply_conflict_history_and_undo(tmp_path) -> None:
    application, _repository = _application(tmp_path)

    unauthorized = _request(application, "GET", "/api/profile/preferences")
    initial_response = _request(
        application,
        "GET",
        "/api/profile/preferences",
        headers=_headers(),
    )
    initial = initial_response.json()["data"]
    created_response = _request(
        application,
        "POST",
        "/api/profile/preference_drafts",
        headers=_headers(),
        json={
            "expectedPreferenceFingerprint": initial["preferenceFingerprint"],
            "patch": {
                "targetRoles": ["Agent Platform Engineer"],
                "preferredCities": ["Shanghai"],
            },
        },
    )
    created = created_response.json()["data"]
    fetched = _request(
        application,
        "GET",
        f"/api/profile/preference_drafts/{created['draftId']}",
        headers=_headers(),
    )
    applied_response = _request(
        application,
        "POST",
        f"/api/profile/preference_drafts/{created['draftId']}/apply",
        headers=_headers(),
        json={
            "expectedPreferenceFingerprint": initial["preferenceFingerprint"],
            "confirmed": True,
            "authorizationNote": "User confirmed the dashboard preview.",
        },
    )
    applied = applied_response.json()["data"]
    stale_response = _request(
        application,
        "POST",
        "/api/profile/preference_drafts",
        headers=_headers(),
        json={
            "expectedPreferenceFingerprint": initial["preferenceFingerprint"],
            "patch": {"targetRoles": ["Stale Writer"]},
        },
    )
    fact_patch = _request(
        application,
        "POST",
        "/api/profile/preference_drafts",
        headers=_headers(),
        json={
            "expectedPreferenceFingerprint": applied["preferences"][
                "preferenceFingerprint"
            ],
            "patch": {"skills": ["must remain a fact"]},
        },
    )
    actor_spoof = _request(
        application,
        "POST",
        "/api/profile/preference_drafts",
        headers=_headers(),
        json={
            "expectedPreferenceFingerprint": applied["preferences"][
                "preferenceFingerprint"
            ],
            "patch": {"targetRoles": ["Spoof"]},
            "actor": "codex",
        },
    )
    source_spoof = _request(
        application,
        "POST",
        "/api/profile/preference_drafts",
        headers=_headers(),
        json={
            "expectedPreferenceFingerprint": applied["preferences"][
                "preferenceFingerprint"
            ],
            "patch": {"targetRoles": ["Spoofed Source"]},
            "source": "dashboard",
        },
    )
    undone_response = _request(
        application,
        "POST",
        "/api/profile/preference_drafts/undo_previous/apply",
        headers=_headers(),
        json={
            "expectedPreferenceFingerprint": applied["preferences"][
                "preferenceFingerprint"
            ],
            "confirmed": True,
            "authorizationNote": "Undo the last preference version.",
        },
    )
    undone = undone_response.json()["data"]

    assert unauthorized.status_code == 401
    assert initial_response.status_code == 200
    assert created_response.status_code == 200
    assert created["actor"] == "user"
    assert created["source"] == "local_api"
    assert created["status"] == "draft"
    assert created["canApply"] is True
    assert fetched.json()["data"]["draftId"] == created["draftId"]
    assert applied_response.status_code == 200
    assert applied["applied"] is True
    assert applied["audit"]["actor"] == "user"
    assert applied["audit"]["source"] == "local_api"
    assert applied["preferences"]["version"] == 2
    assert applied["preferences"]["preferences"]["targetRoles"] == [
        "Agent Platform Engineer"
    ]
    assert (
        applied["preferences"]["factFingerprint"]
        == initial["factFingerprint"]
    )
    assert stale_response.status_code == 409
    assert stale_response.json()["error"]["code"] == "preference_conflict"
    assert stale_response.json()["error"]["details"][
        "currentPreferenceFingerprint"
    ] == applied["preferences"]["preferenceFingerprint"]
    assert fact_patch.status_code == 400
    assert actor_spoof.status_code == 422
    assert source_spoof.status_code == 422
    assert undone_response.status_code == 200
    assert undone["preferences"]["version"] == 3
    assert undone["preferences"]["preferences"]["targetRoles"] == initial[
        "preferences"
    ]["targetRoles"]
    assert undone["preferences"]["factFingerprint"] == initial["factFingerprint"]
    assert undone["audit"]["actor"] == "user"
    assert undone["audit"]["source"] == "history_undo"


def test_candidate_preference_reassessment_failure_is_retryable_and_sanitized(
    tmp_path,
    monkeypatch,
) -> None:
    application, _repository = _application(tmp_path)
    initial = _request(
        application,
        "GET",
        "/api/profile/preferences",
        headers=_headers(),
    ).json()["data"]
    created = _request(
        application,
        "POST",
        "/api/profile/preference_drafts",
        headers=_headers(),
        json={
            "expectedPreferenceFingerprint": initial["preferenceFingerprint"],
            "patch": {"preferredIndustries": ["Developer Tools"]},
        },
    ).json()["data"]
    original_refresh = OpportunityAssessmentRefreshService.refresh_current

    def fail_refresh(_self):
        raise RuntimeError("C:/private/reassessment_secret.txt")

    monkeypatch.setattr(
        OpportunityAssessmentRefreshService,
        "refresh_current",
        fail_refresh,
    )
    applied_response = _request(
        application,
        "POST",
        f"/api/profile/preference_drafts/{created['draftId']}/apply",
        headers=_headers(),
        json={
            "expectedPreferenceFingerprint": initial["preferenceFingerprint"],
            "confirmed": True,
            "authorizationNote": "Confirmed despite deferred reassessment.",
        },
    )
    monkeypatch.setattr(
        OpportunityAssessmentRefreshService,
        "refresh_current",
        original_refresh,
    )
    retry_response = _request(
        application,
        "POST",
        "/api/profile/preferences/reassess",
        headers=_headers(),
        json={"profileId": "primary"},
    )
    current = _request(
        application,
        "GET",
        "/api/profile/preferences",
        headers=_headers(),
    ).json()["data"]

    assert applied_response.status_code == 200
    applied = applied_response.json()["data"]
    assert applied["applied"] is True
    assert applied["reassessmentPending"] is True
    assert applied["errorPresent"] is True
    assert "reassessment_secret" not in applied_response.text
    assert retry_response.status_code == 200
    assert retry_response.json()["data"]["reassessmentPending"] is False
    assert retry_response.json()["data"]["errorPresent"] is False
    assert current["reassessment"]["pending"] is False


def test_non_loopback_binding_is_rejected(tmp_path) -> None:
    settings = CareerAgentApiSettings(
        career_database_path=tmp_path / "career.sqlite3",
        access_token=ACCESS_TOKEN,
        host="0.0.0.0",
    )

    with pytest.raises(ValueError, match="回环地址"):
        create_http_application(settings=settings)


def test_portfolio_workflow_plans_and_seeds_without_opportunity_id(tmp_path) -> None:
    application, repository = _application(tmp_path)

    planned = _request(
        application,
        "GET",
        "/api/v1/workflow/portfolio?limit=5",
        headers=_headers(),
    )
    seeded = _request(
        application,
        "POST",
        "/api/v1/workflow/portfolio/seed-next?limit=5",
        headers=_headers(),
    )

    assert planned.status_code == 200
    plan = planned.json()["data"]
    assert plan["selected"]["opportunityId"] == "job_agent_api"
    assert plan["selected"]["nextWorkType"] == "requirements_sync"
    assert plan["liveExternalWritesEnabled"] is False
    assert seeded.status_code == 200
    result = seeded.json()["data"]
    assert result["created"] is True
    assert result["workItem"]["opportunity_id"] == "job_agent_api"
    assert result["workItem"]["risk_level"] == "read"
    assert len(repository.list_codex_work_items(status="pending", limit=20)) == 1


def test_portfolio_workflow_limit_is_bounded(tmp_path) -> None:
    application, _ = _application(tmp_path)

    response = _request(
        application,
        "GET",
        "/api/v1/workflow/portfolio?limit=101",
        headers=_headers(),
    )

    assert response.status_code == 422


def _assert_local_only(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["meta"]["liveExternalWritesEnabled"] is False
    return payload["data"]


def test_resume_workspace_routes_are_authenticated_and_create_revision_only(
    tmp_path,
) -> None:
    application, _ = _application(tmp_path)

    unauthorized = _request(application, "GET", "/api/v1/resumes")
    master = _request(
        application,
        "POST",
        "/api/v1/resumes/master",
        headers=_headers(),
        json={"profile_id": "primary"},
    )

    assert unauthorized.status_code == 401
    assert unauthorized.json()["meta"]["liveExternalWritesEnabled"] is False
    master_data = _assert_local_only(master)
    head = master_data["revision"]
    created = _request(
        application,
        "POST",
        f"/api/v1/resumes/{head['resumeId']}/revisions",
        headers=_headers(),
        json={
            "expected_head_revision_id": head["revisionId"],
            "content": head["content"],
        },
    )
    created_data = _assert_local_only(created)
    created_revision = created_data["revision"]

    assert created_revision["createdBy"] == "codex"
    assert created_revision["status"] in {"draft", "fact_review_required"}
    assert created_revision["status"] != "approved"
    assert created_data["approvalAllowedForCodex"] is False
    detail = _request(
        application,
        "GET",
        f"/api/v1/resume-revisions/{created_revision['revisionId']}",
        headers=_headers(),
    )
    assert _assert_local_only(detail)["revision"]["revisionId"] == created_revision[
        "revisionId"
    ]

    unexpected = _request(
        application,
        "POST",
        "/api/v1/resumes/master",
        headers=_headers(),
        json={"profile_id": "primary", "approve": True},
    )
    assert unexpected.status_code == 422
    assert unexpected.json()["meta"]["liveExternalWritesEnabled"] is False


def test_interview_workspace_builds_ai_demonstration_without_human_answer_route(
    tmp_path,
) -> None:
    application, _ = _application(tmp_path)

    created = _request(
        application,
        "POST",
        "/api/v1/jobs/job_agent_api/interview-sessions",
        headers=_headers(),
        json={
            "mode": "ai_demonstration",
            "round_type": "technical",
            "difficulty": "normal",
            "question_count": 1,
            "model": "codex_offline_test",
        },
    )
    session_data = _assert_local_only(created)
    session_id = session_data["session"]["session_id"]

    questions = _request(
        application,
        "POST",
        f"/api/v1/interview-sessions/{session_id}/questions",
        headers=_headers(),
        json={
            "question_set": {
                "questions": [
                    {
                        "questionType": "technical",
                        "questionText": "请说明如何给智能体工作流设计可审计边界。",
                        "difficulty": "normal",
                        "competencyTags": ["系统设计"],
                        "requirementRefs": [],
                        "candidateClaimRefs": [],
                        "researchEvidenceRefs": [],
                        "rubric": {"expectedPoints": ["权限", "审计", "回滚"]},
                        "expectedMinutes": 3,
                    }
                ]
            }
        },
    )
    question_data = _assert_local_only(questions)
    question_id = question_data["questions"][0]["question_id"]
    assert "rubric" not in question_data["questions"][0]

    ai_answer = _request(
        application,
        "POST",
        f"/api/v1/interview-sessions/{session_id}/ai-demo-answers/{question_id}",
        headers=_headers(),
        json={
            "ai_answer": {
                "answer": "我会先划分最小权限工具，再记录输入、决策与结果，并为高风险动作设置人工门。",
                "usedClaimIds": [],
                "placeholders": [],
            }
        },
    )
    answer_data = _assert_local_only(ai_answer)
    assert answer_data["speaker"] == "ai_candidate"
    answer_turn_id = answer_data["turn_id"]

    evaluation = _request(
        application,
        "POST",
        f"/api/v1/interview-sessions/{session_id}/evaluations/{answer_turn_id}",
        headers=_headers(),
        json={
            "evaluation": {
                "dimensionScores": {
                    "relevance": 85,
                    "structure": 80,
                    "technical_accuracy": 85,
                    "evidence_quality": 70,
                    "clarity": 85,
                    "honesty": 90,
                },
                "strengths": ["安全边界清楚"],
                "weaknesses": ["缺少失败案例"],
                "missingPoints": ["降级策略"],
                "evidenceFindings": [],
                "pendingConfirmationClaims": [],
                "improvedAnswer": "补充幂等、降级、回滚和离线评测闭环。",
                "improvedAnswerClaimIds": [],
                "coachingActions": ["准备一个故障恢复案例"],
                "followUpQuestion": "如何验证权限边界没有回归？",
            }
        },
    )
    evaluation_data = _assert_local_only(evaluation)
    assert evaluation_data["provider"] == "codex"

    report = _request(
        application,
        "POST",
        f"/api/v1/interview-sessions/{session_id}/reports",
        headers=_headers(),
        json={
            "report": {
                "summary": "安全意识较好，需要补足可量化的故障恢复案例。",
                "recurringIssues": ["证据量化不足"],
                "pendingConfirmationClaims": [],
                "preparationPlan": ["整理一次失败恢复复盘"],
                "readiness": "needs_practice",
            }
        },
    )
    report_data = _assert_local_only(report)
    assert report_data["report"]["provider"] == "codex"
    assert report_data["session"]["status"] == "completed"


def test_offer_workspace_only_adds_source_linked_unreviewed_claims(tmp_path) -> None:
    application, _ = _application(tmp_path)

    created = _request(
        application,
        "POST",
        "/api/v1/jobs/job_agent_api/offers",
        headers=_headers(),
        json={"source_label": "离线书面Offer摘录"},
    )
    offer_data = _assert_local_only(created)
    offer_id = offer_data["package"]["offer_id"]
    offer_version_id = offer_data["version"]["offer_version_id"]
    assert offer_data["reviewed"] is False
    assert offer_data["confirmed"] is False

    claim = _request(
        application,
        "POST",
        f"/api/v1/offer-versions/{offer_version_id}/claims",
        headers=_headers(),
        json={
            "term_code": "currency",
            "value": "CNY",
            "claim_type": "document_fact",
            "source_type": "offer_document",
            "source_reference": "offer_document_sha256:offline_fixture",
            "source_excerpt": "薪资币种：人民币",
            "confidence": 90,
        },
    )
    claim_data = _assert_local_only(claim)
    assert claim_data["claim"]["review_status"] == "unreviewed"
    assert claim_data["reviewed"] is False
    assert claim_data["confirmed"] is False
    assert claim_data["codexMayResolve"] is False

    detail = _request(
        application,
        "GET",
        f"/api/v1/offers/{offer_id}",
        headers=_headers(),
    )
    assert _assert_local_only(detail)["package"]["offer_id"] == offer_id

    actor_spoof = _request(
        application,
        "POST",
        f"/api/v1/offer-versions/{offer_version_id}/claims",
        headers=_headers(),
        json={
            "term_code": "currency",
            "value": "CNY",
            "claim_type": "document_fact",
            "source_type": "offer_document",
            "source_reference": "offer_document_sha256:offline_fixture",
            "review_status": "user_confirmed",
        },
    )
    assert actor_spoof.status_code == 422
    assert actor_spoof.json()["meta"]["liveExternalWritesEnabled"] is False


def test_source_document_list_is_authenticated_owner_scoped_and_path_free(
    tmp_path,
) -> None:
    application, repository = _application(tmp_path)
    authorized, _segment = _save_source_document(
        repository,
        document_id="candidate_authorized",
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        text="项目经历：使用Python搭建自动化评测工作流。",
        granted=True,
    )
    _save_source_document(
        repository,
        document_id="candidate_locked",
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        text="未授权资料。",
        granted=False,
    )
    _save_source_document(
        repository,
        document_id="candidate_other_profile",
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="other_profile",
        text="其他候选人资料。",
        granted=True,
    )

    unauthorized = _request(
        application,
        "GET",
        "/api/v1/source-documents",
        params={"owner_type": "candidate_profile", "owner_id": "primary"},
    )
    response = _request(
        application,
        "GET",
        "/api/v1/source-documents",
        headers=_headers(),
        params={
            "owner_type": "candidate_profile",
            "owner_id": "primary",
            "document_kind": "candidate",
        },
    )

    assert unauthorized.status_code == 401
    assert response.status_code == 200
    documents = response.json()["data"]
    assert [item["documentId"] for item in documents] == [authorized.document_id]
    serialized = json.dumps(documents, ensure_ascii=False)
    assert "source_path" not in serialized
    assert "C:/private" not in serialized

    path_injection = _request(
        application,
        "GET",
        "/api/v1/source-documents",
        headers=_headers(),
        params={
            "owner_type": "candidate_profile",
            "owner_id": "primary",
            "source_path": "C:/private/steal.txt",
        },
    )
    assert path_injection.status_code == 422


def test_source_document_list_supports_authorized_generic_scope(tmp_path) -> None:
    application, repository = _application(tmp_path)
    document, _segment = _save_source_document(
        repository,
        document_id="generic_authorized",
        document_kind="generic",
        owner_type="none",
        owner_id="",
        text="通用职业资料。",
        granted=True,
    )

    response = _request(
        application,
        "GET",
        "/api/v1/source-documents",
        headers=_headers(),
        params={"owner_type": "none", "owner_id": "", "document_kind": "generic"},
    )

    assert response.status_code == 200
    assert [item["documentId"] for item in response.json()["data"]] == [
        document.document_id
    ]


def test_source_document_context_is_authorized_redacted_bounded_and_cacheable(
    tmp_path,
) -> None:
    application, repository = _application(tmp_path)
    authorized, _segment = _save_source_document(
        repository,
        document_id="candidate_context",
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        text=(
            "项目经历：使用Python构建Agent评测。手机号13812345678，"
            "邮箱 candidate@example.com。"
        ),
        granted=True,
    )
    locked, _locked_segment = _save_source_document(
        repository,
        document_id="candidate_context_locked",
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        text="未授权的项目资料。",
        granted=False,
    )

    locked_response = _request(
        application,
        "GET",
        f"/api/v1/source-documents/{locked.document_id}/context",
        headers=_headers(),
    )
    assert locked_response.status_code == 403
    assert locked_response.json()["error"]["code"] == "forbidden"

    response = _request(
        application,
        "GET",
        f"/api/v1/source-documents/{authorized.document_id}/context",
        headers=_headers(),
        params=[
            ("query", "Python Agent"),
            ("term_codes", "project"),
            ("max_chars", "500"),
        ],
    )
    assert response.status_code == 200
    context = response.json()["data"]
    assert context["maxChars"] == 500
    assert context["returnedCharacters"] <= 500
    assert context["redactionApplied"] is True
    serialized = json.dumps(context, ensure_ascii=False)
    assert "13812345678" not in serialized
    assert "candidate@example.com" not in serialized
    assert "C:/private" not in serialized

    not_modified = _request(
        application,
        "GET",
        f"/api/v1/source-documents/{authorized.document_id}/context",
        headers=_headers(),
        params=[
            ("query", "Python Agent"),
            ("term_codes", "project"),
            ("max_chars", "500"),
            ("if_none_match", context["fingerprint"]),
        ],
    )
    assert not_modified.status_code == 200
    assert not_modified.json()["data"]["notModified"] is True


def test_candidate_document_proposal_api_only_creates_unconfirmed_drafts(
    tmp_path,
) -> None:
    application, repository = _application(tmp_path)
    document, segment = _save_source_document(
        repository,
        document_id="candidate_proposal_api",
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
        text="项目经历：本人负责使用Python设计Agent工作流和离线评测。",
        granted=True,
    )
    payload = {
        "expected_document_fingerprint": document.content_fingerprint,
        "profile_id": "primary",
        "records": [
            {
                "evidence_type": "project",
                "title": "Agent工作流项目",
                "objective": "建设可复现的Agent工作流。",
                "responsibilities": ["设计Agent工作流"],
                "technical_stack": ["Python"],
                "challenges": ["需要离线验证"],
                "actions": ["搭建离线评测"],
                "verifiable_results": ["保留评测结果"],
                "retrospective": "继续补充边界用例。",
                "claims": [
                    {
                        "claim_type": "responsibility",
                        "statement": "本人负责使用Python设计Agent工作流。",
                        "canonical_name": "Agent工作流",
                        "skills": ["Python"],
                        "tags": ["项目"],
                        "metrics": [],
                        "use_scopes": ["resume", "interview"],
                        "source_anchors": [
                            {
                                "segment_id": segment.segment_id,
                                "excerpt": "本人负责使用Python设计Agent工作流",
                            }
                        ],
                    }
                ],
            }
        ],
    }

    unauthorized = _request(
        application,
        "POST",
        f"/api/v1/source-documents/{document.document_id}/candidate-evidence-drafts",
        json=payload,
    )
    response = _request(
        application,
        "POST",
        f"/api/v1/source-documents/{document.document_id}/candidate-evidence-drafts",
        headers=_headers(),
        json=payload,
    )

    assert unauthorized.status_code == 401
    data = _assert_local_only(response)
    assert data["actor"] == "codex"
    assert data["confirmationPerformed"] is False
    aggregate = data["evidenceRecords"][0]
    assert aggregate["record"]["status"] == "draft"
    assert aggregate["record"]["source_kind"] == "model_suggestion"
    assert aggregate["claims"][0]["status"] == "draft"
    assert repository.confirmed_candidate_evidence_aggregates() == []

    privileged = dict(payload)
    privileged["source_path"] = "C:/private/steal.md"
    privileged["actor"] = "user"
    privileged["status"] = "user_confirmed"
    rejected = _request(
        application,
        "POST",
        f"/api/v1/source-documents/{document.document_id}/candidate-evidence-drafts",
        headers=_headers(),
        json=privileged,
    )
    assert rejected.status_code == 422
    assert len(repository.list_candidate_evidence_records()) == 1


def test_offer_document_proposal_api_only_creates_unreviewed_claims(tmp_path) -> None:
    application, repository = _application(tmp_path)
    created = _request(
        application,
        "POST",
        "/api/v1/jobs/job_agent_api/offers",
        headers=_headers(),
        json={"source_label": "本地Offer文档"},
    )
    offer_version_id = _assert_local_only(created)["version"]["offer_version_id"]
    document, segment = _save_source_document(
        repository,
        document_id="offer_proposal_api",
        document_kind="offer",
        owner_type="offer_version",
        owner_id=offer_version_id,
        text="薪资币种：人民币（CNY）。",
        granted=True,
    )

    response = _request(
        application,
        "POST",
        (
            f"/api/v1/source-documents/{document.document_id}/offer-versions/"
            f"{offer_version_id}/term-claim-drafts"
        ),
        headers=_headers(),
        json={
            "expected_document_fingerprint": document.content_fingerprint,
            "document_source_type": "offer_document",
            "claims": [
                {
                    "term_code": "currency",
                    "value": "CNY",
                    "segment_id": segment.segment_id,
                    "source_excerpt": "薪资币种：人民币（CNY）",
                    "confidence": 95,
                    "normalization_note": "人民币规范化为CNY",
                }
            ],
        },
    )

    data = _assert_local_only(response)
    assert data["reviewed"] is False
    assert data["confirmed"] is False
    assert data["claimCount"] == 1
    detail = _request(
        application,
        "GET",
        f"/api/v1/offer-versions/{offer_version_id}",
        headers=_headers(),
    )
    version = _assert_local_only(detail)
    assert version["claims"][0]["review_status"] == "unreviewed"
    assert version["codexMayReviewResolveOrConfirm"] is False

    privileged = _request(
        application,
        "POST",
        (
            f"/api/v1/source-documents/{document.document_id}/offer-versions/"
            f"{offer_version_id}/term-claim-drafts"
        ),
        headers=_headers(),
        json={
            "expected_document_fingerprint": document.content_fingerprint,
            "claims": [
                {
                    "term_code": "currency",
                    "value": "CNY",
                    "segment_id": segment.segment_id,
                    "source_excerpt": "薪资币种：人民币（CNY）",
                    "actor": "user",
                    "review_status": "user_confirmed",
                }
            ],
            "source_path": "C:/private/offer.pdf",
        },
    )
    assert privileged.status_code == 422


def test_learning_center_api_is_cached_scoped_and_draft_only(tmp_path) -> None:
    application, repository = _application(tmp_path)
    repository.replace_job_requirements(
        "job_agent_api",
        [
            JobRequirement(
                requirement_id="requirement_learning_docker",
                opportunity_id="job_agent_api",
                category="skill",
                canonical_name="Docker",
                requirement_text="要求掌握Docker部署",
                importance="required",
                learnability="quick",
                confidence=95,
            ),
            JobRequirement(
                requirement_id="requirement_learning_experience",
                opportunity_id="job_agent_api",
                category="experience",
                canonical_name="2年经验",
                requirement_text="要求两年以上相关经验",
                importance="required",
                learnability="constraint",
                confidence=95,
            ),
        ],
    )

    unauthorized = _request(
        application,
        "GET",
        "/api/v1/learning-plans",
        params={"profile_id": "primary"},
    )
    assert unauthorized.status_code == 401

    created = _request(
        application,
        "POST",
        "/api/v1/learning-plans",
        headers=_headers(),
        json={
            "profile_id": "primary",
            "opportunity_id": "job_agent_api",
            "weekly_minutes": 300,
            "duration_days": 14,
        },
    )
    snapshot = _assert_local_only(created)
    plan = snapshot["plan"]
    assert plan["status"] == "draft"
    assert plan["created_by"] == "codex"
    plan_id = plan["plan_id"]
    learnable_gap = next(item for item in snapshot["gaps"] if item["gap_type"] == "skill")
    constraint_gap = next(
        item for item in snapshot["gaps"] if item["gap_type"] == "constraint"
    )
    assert all(task["gap_id"] != constraint_gap["gap_id"] for task in snapshot["tasks"])

    privileged_plan = _request(
        application,
        "POST",
        "/api/v1/learning-plans",
        headers=_headers(),
        json={
            "profile_id": "primary",
            "actor": "user",
            "status": "active",
        },
    )
    assert privileged_plan.status_code == 422

    listed = _request(
        application,
        "GET",
        "/api/v1/learning-plans",
        headers=_headers(),
        params={"profile_id": "primary"},
    )
    listed_data = _assert_local_only(listed)
    assert [item["plan"]["plan_id"] for item in listed_data] == [plan_id]

    brief_response = _request(
        application,
        "GET",
        f"/api/v1/learning-plans/{plan_id}/brief",
        headers=_headers(),
    )
    brief = _assert_local_only(brief_response)
    assert brief["notModified"] is False
    assert brief["safeProjection"]["rawJobDescriptionIncluded"] is False
    assert brief["safeProjection"]["fullInterviewAnswersIncluded"] is False

    unchanged = _request(
        application,
        "GET",
        f"/api/v1/learning-plans/{plan_id}/brief",
        headers=_headers(),
        params={"known_fingerprint": brief["fingerprint"]},
    )
    unchanged_data = _assert_local_only(unchanged)
    assert unchanged_data["notModified"] is True
    assert unchanged_data["changedSections"] == []
    assert "topGaps" not in unchanged_data

    detail = _request(
        application,
        "GET",
        (
            f"/api/v1/learning-plans/{plan_id}/details/gap/"
            f"{constraint_gap['gap_id']}"
        ),
        headers=_headers(),
    )
    detail_data = _assert_local_only(detail)
    assert detail_data["entity"]["gap_type"] == "constraint"
    assert detail_data["rawSourceTextIncluded"] is False

    base_task_payload = {
        "task_type": "review",
        "title": "复盘Docker部署",
        "objective": "围绕已识别缺口生成本地学习任务草稿。",
        "steps": ["复盘镜像与容器", "整理部署检查清单"],
        "success_criteria": ["用户检查清单并确认内容准确"],
        "estimated_minutes": 30,
        "expected_plan_revision": plan["revision"],
    }
    hard_constraint = _request(
        application,
        "POST",
        f"/api/v1/learning-plans/{plan_id}/task-drafts",
        headers=_headers(),
        json={**base_task_payload, "gap_id": constraint_gap["gap_id"]},
    )
    assert hard_constraint.status_code == 400
    assert "硬约束" in hard_constraint.json()["error"]["message"]

    proposed = _request(
        application,
        "POST",
        f"/api/v1/learning-plans/{plan_id}/task-drafts",
        headers=_headers(),
        json={**base_task_payload, "gap_id": learnable_gap["gap_id"]},
    )
    proposed_data = _assert_local_only(proposed)
    codex_task = next(
        item for item in proposed_data["tasks"] if item["created_by"] == "codex"
    )
    assert proposed_data["plan"]["status"] == "draft"
    assert codex_task["status"] == "draft"

    increment = _request(
        application,
        "GET",
        f"/api/v1/learning-plans/{plan_id}/brief",
        headers=_headers(),
        params={
            "known_fingerprint": brief["fingerprint"],
            "known_plan_fingerprint": brief["sectionFingerprints"]["plan"],
            "known_gaps_fingerprint": brief["sectionFingerprints"]["gaps"],
            "known_tasks_fingerprint": brief["sectionFingerprints"]["tasks"],
            "known_attempts_fingerprint": brief["sectionFingerprints"]["attempts"],
        },
    )
    increment_data = _assert_local_only(increment)
    assert increment_data["notModified"] is False
    assert set(increment_data["changedSections"]) == {"plan", "tasks"}

    privileged_task = _request(
        application,
        "POST",
        f"/api/v1/learning-plans/{plan_id}/task-drafts",
        headers=_headers(),
        json={
            **base_task_payload,
            "gap_id": learnable_gap["gap_id"],
            "actor": "user",
            "status": "completed",
        },
    )
    assert privileged_task.status_code == 422

    openapi_paths = set(_request(application, "GET", "/openapi.json").json()["paths"])
    learning_paths = {
        path for path in openapi_paths if path.startswith("/api/v1/learning-plans")
    }
    assert learning_paths == {
        "/api/v1/learning-plans",
        "/api/v1/learning-plans/{plan_id}/brief",
        "/api/v1/learning-plans/{plan_id}/details/{kind}/{entity_id}",
        "/api/v1/learning-plans/{plan_id}/task-drafts",
    }
    assert not any(
        term in path.casefold()
        for path in learning_paths
        for term in ("activate", "confirm", "complete", "finish")
    )


def test_workspace_openapi_has_no_privileged_or_external_write_routes(tmp_path) -> None:
    application, _ = _application(tmp_path)
    openapi = _request(application, "GET", "/openapi.json").json()
    paths = set(openapi["paths"])

    assert "/api/v1/resumes/{resume_id}/revisions" in paths
    assert "/api/v1/interview-sessions/{session_id}/ai-demo-answers/{question_id}" in paths
    assert "/api/v1/offer-versions/{offer_version_id}/claims" in paths
    forbidden_route_terms = {"approve", "review", "confirm", "send", "submit"}
    assert not any(
        term in path.casefold()
        for path in paths
        for term in forbidden_route_terms
    )
    assert not any("user-answer" in path.casefold() for path in paths)


def test_structured_workspace_payloads_are_bounded(tmp_path) -> None:
    application, _ = _application(tmp_path)
    too_deep: dict[str, Any] = {"leaf": "value"}
    for index in range(10):
        too_deep = {f"level_{index}": too_deep}

    response = _request(
        application,
        "POST",
        "/api/v1/resumes/resume_demo/revisions",
        headers=_headers(),
        json={
            "expected_head_revision_id": "revision_demo",
            "content": too_deep,
        },
    )

    assert response.status_code == 422
    assert response.json()["meta"]["liveExternalWritesEnabled"] is False

    missing = _request(
        application,
        "GET",
        "/api/v1/route-that-does-not-exist",
        headers=_headers(),
    )
    assert missing.status_code == 404
    assert missing.json()["meta"]["liveExternalWritesEnabled"] is False
