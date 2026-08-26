from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from desktop_reply_agent.candidate_communication_schema import (
    apply_candidate_communication_schema_v19,
    verify_candidate_communication_schema,
)
from desktop_reply_agent.candidate_communication_web_facade import (
    CANDIDATE_COMMUNICATION_WEB_CONTRACT,
    CandidateCommunicationWebFacade,
)
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import (
    CompanyResearchEvidence,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository


RAW_HYPOTHESIS = "我没有确认但可能领导过500人团队"
RAW_INBOUND = "你熟悉 Python 吗？ INTERNAL-INBOUND-ONLY"
RAW_PATH = r"C:/Users/Public\Documents\private_resume.pdf"
RAW_EMAIL = "private.owner@example.com"
RAW_PHONE = "13800000000"
RAW_TOKEN = "a" * 48


def _repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    with repository._connection() as connection:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version == 18:
            apply_candidate_communication_schema_v19(connection)
        else:
            assert version >= 19
            verify_candidate_communication_schema(connection)
    return repository


def _seed(repository: CareerRepository) -> None:
    opportunity_id = "opportunity:web-facade"
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id=opportunity_id,
            company_name="甲公司",
            job_title="AI 自动化工程师",
            city="上海",
            source="manual",
            source_url="https://jobs.example/ai-automation",
            source_title="甲公司招聘页",
            jd_text="负责可审计的企业工作流自动化。" * 5,
            role_responsibilities="设计工作流并与业务团队协作。" * 5,
        )
    )
    repository.replace_job_requirements(
        opportunity_id,
        [
            JobRequirement(
                requirement_id="requirement:web-python",
                opportunity_id=opportunity_id,
                category="skill",
                canonical_name="Python",
                requirement_text="岗位要求 Python；这不是候选人事实。",
                importance="required",
                learnability="medium",
                source_kind="jd",
                confidence=95,
            )
        ],
    )
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="research:web-public",
            opportunity_id=opportunity_id,
            category="product",
            source_url=(
                "https://embedded-user:embedded-password@official.example/"
                f"products?token={RAW_TOKEN}#private"
            ),
            source_title=f"甲公司产品页 {RAW_EMAIL}",
            summary="甲公司的公开产品页强调可审计的企业自动化。",
            confidence=95,
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    )
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="research:web-private-looking",
            opportunity_id=opportunity_id,
            category="other",
            source_url="file:///C:/Users/Public/private.txt",
            source_title=f"内部摘录 {RAW_PATH}",
            summary=f"不要公开 {RAW_PATH} {RAW_EMAIL} {RAW_PHONE} {RAW_TOKEN}",
            confidence=80,
            claim_type="reported_claim",
            source_type="manual",
            source_tier="secondary",
        )
    )
    evidence = CandidateEvidenceService(repository)
    draft = evidence.create_draft(
        evidence_type="project",
        title="本人确认材料",
        evidence_id="candidate_evidence:web",
        source_kind="manual",
        objective="为候选人招聘沟通提供逐项确认的原子事实。",
        claims=[
            {
                "claimId": "claim:web-python",
                "claimType": "skill",
                "statement": "我在已确认项目中使用 Python 编写数据处理组件。",
                "canonicalName": "Python",
                "skills": ["Python"],
                "useScopes": ["analysis", "recruiter_chat", "interview"],
            },
            {
                "claimId": "claim:web-contact",
                "claimType": "other",
                "statement": f"我本人确认用于招聘沟通的联系电话为 {RAW_PHONE}。",
                "tags": ["contact_details"],
                "useScopes": ["analysis", "recruiter_chat"],
            },
        ],
    )
    evidence.confirm(
        str(draft["record"]["evidence_id"]),
        expected_version=int(draft["record"]["version"]),
        actor="user",
    )


@pytest.fixture()
def facade(tmp_path: Path) -> CandidateCommunicationWebFacade:
    repository = _repository(tmp_path)
    _seed(repository)
    return CandidateCommunicationWebFacade(repository)


def _save_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "opportunityId": "opportunity:web-facade",
        "conversationKey": "conversation:web-facade",
        "inboundMessageId": "message:web-one",
        "inboundMessage": RAW_INBOUND,
        "inboundReceivedAt": "2026-08-01T10:00:00+00:00",
        "tone": "professional_technical",
        "communicationKind": "hr_reply",
        "selectedCandidateClaimIds": ["claim:web-python"],
        "selectedResearchEvidenceIds": ["research:web-public"],
        "pendingHypotheses": [RAW_HYPOTHESIS],
    }
    payload.update(overrides)
    return payload


def _approval_payload(workspace: dict[str, Any]) -> dict[str, Any]:
    current = workspace["workspace"]
    version = current["version"]
    bindings = version["bindings"]
    return {
        "expectedRevision": current["draft"]["revision"],
        "inboundMessage": RAW_INBOUND,
        "expectedContentFingerprint": version["contentFingerprint"],
        "expectedCandidateFactsFingerprint": bindings[
            "candidateFactsFingerprint"
        ],
        "expectedOpportunitySourceFingerprint": bindings[
            "opportunitySourceFingerprint"
        ],
        "expectedAnalysisContextFingerprint": bindings[
            "analysisContextFingerprint"
        ],
        "expectedInboundMessageFingerprint": bindings[
            "inboundMessageFingerprint"
        ],
        "confirmedSensitiveFields": [],
    }


def _all_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {
            key
            for nested in value.values()
            for key in _all_keys(nested)
        }
    if isinstance(value, list):
        return {key for nested in value for key in _all_keys(nested)}
    return set()


def _assert_public(value: object) -> None:
    serialized = json.dumps(value, ensure_ascii=False)
    assert RAW_INBOUND not in serialized
    assert RAW_HYPOTHESIS not in serialized
    assert RAW_PATH not in serialized
    assert RAW_EMAIL not in serialized
    assert RAW_PHONE not in serialized
    assert RAW_TOKEN not in serialized
    assert not {
        "path",
        "localPath",
        "sourcePath",
        "absolutePath",
        "pendingHypotheses",
        "inboundMessage",
        "sampleText",
        "profileId",
    } & _all_keys(value)


def test_true_empty_workspace_has_frozen_safety_and_no_demo(
    facade: CandidateCommunicationWebFacade,
) -> None:
    workspace = facade.workspace()
    assert workspace["contractVersion"] == CANDIDATE_COMMUNICATION_WEB_CONTRACT
    assert workspace["workspace"] is None
    assert workspace["emptyState"] is True
    assert len(workspace["tones"]) == 3
    assert workspace["externalWrite"] is False
    assert workspace["safety"] == {
        "candidateOnly": True,
        "localDraftOnlyUntilUserApproval": True,
        "runtimeEnabled": False,
        "externalExecutionEnabled": False,
        "hrSendEnabled": False,
        "externalWrite": False,
        "unconfirmedHypothesesIncludedInBody": False,
        "privateValuesExposed": False,
    }
    _assert_public(workspace)


def test_detected_inbound_workspace_enforces_exact_message_binding(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    _seed(repository)
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-01T10:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "conversation:web-detected",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI 自动化工程师",
                    "unreadCount": 1,
                    "lastMessage": {
                        "direction": "recruiter",
                        "text": RAW_INBOUND,
                        "externalMessageId": "message_web_detected",
                        "observedAt": "2026-08-01T10:00:00+00:00",
                    },
                }
            ],
        }
    )
    facade = CandidateCommunicationWebFacade(
        repository,
        automation_store=store,
    )
    detected = facade.workspace()["inbound"]["items"][0]
    prefill = detected["draftPrefill"]
    assert detected["binding"]["status"] == "verified"
    assert detected["companyName"] == "甲公司"
    assert detected["jobTitle"] == "AI 自动化工程师"

    payload = _save_payload(
        conversationKey=prefill["conversationKey"],
        inboundMessageId=prefill["inboundMessageId"],
        inboundMessage=prefill["messageText"],
        inboundReceivedAt=prefill["receivedAt"],
    )
    with pytest.raises(ValueError, match="正文与本地指纹绑定内容不一致"):
        facade.save_draft({**payload, "inboundMessage": "被替换的消息"})

    saved = facade.save_draft(payload)

    assert saved["workspace"]["draft"]["opportunityId"] == "opportunity:web-facade"
    assert saved["workspace"]["draft"]["inboundMessageFingerprint"]


def test_approved_recruiter_draft_bridges_exact_reply_without_sending(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    _seed(repository)
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-01T10:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "conversation:web-bridge",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI 自动化工程师",
                    "unreadCount": 1,
                    "lastMessage": {
                        "direction": "recruiter",
                        "text": RAW_INBOUND,
                        "externalMessageId": "message_web_bridge",
                        "observedAt": "2026-08-01T10:00:00+00:00",
                    },
                }
            ],
        }
    )
    facade = CandidateCommunicationWebFacade(repository, automation_store=store)
    prefill = facade.workspace()["inbound"]["items"][0]["draftPrefill"]
    created = facade.save_draft(
        _save_payload(
            conversationKey=prefill["conversationKey"],
            inboundMessageId=prefill["inboundMessageId"],
            inboundMessage=prefill["messageText"],
            inboundReceivedAt=prefill["receivedAt"],
            pendingHypotheses=[],
        )
    )
    draft_id = created["workspace"]["draft"]["draftId"]

    approved = facade.approve_for_queue(draft_id, _approval_payload(created))

    bridge = approved["workspace"]["executionBridge"]
    assert bridge["linked"] is True
    assert bridge["status"] == "awaiting_external_authorization"
    assert bridge["requiresCurrentExternalAuthorization"] is True
    reply = store.list_reply_queue()[0]
    assert reply["status"] == "awaiting_external_authorization"
    assert reply["risk_level"] == "user_approved"
    assert reply["communication_queue_intent_id"] == approved["workspace"]["queue"][
        "queueIntentId"
    ]
    assert "\n" in str(reply["reply_text"])
    assert store.claim_next_reply() is None

    duplicate = facade.execution_bridge.bridge_draft(draft_id)  # type: ignore[union-attr]
    assert duplicate["reply_id"] == reply["reply_id"]
    assert len(store.list_reply_queue()) == 1


def test_newer_recruiter_message_supersedes_bridged_approved_reply(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    _seed(repository)
    store = CandidateAutomationStore(tmp_path / "automation.sqlite3")
    conversation = {
        "conversationId": "conversation:web-supersede",
        "recruiterName": "同姓女士",
        "companyName": "甲公司",
        "jobTitle": "AI 自动化工程师",
        "unreadCount": 1,
        "lastMessage": {
            "direction": "recruiter",
            "text": RAW_INBOUND,
            "externalMessageId": "message_web_old",
            "observedAt": "2026-08-01T10:00:00+00:00",
        },
    }
    store.record_inbox_snapshot(
        {"observedAt": "2026-08-01T10:00:00+00:00", "conversations": [conversation]}
    )
    facade = CandidateCommunicationWebFacade(repository, automation_store=store)
    prefill = facade.workspace()["inbound"]["items"][0]["draftPrefill"]
    created = facade.save_draft(
        _save_payload(
            conversationKey=prefill["conversationKey"],
            inboundMessageId=prefill["inboundMessageId"],
            inboundMessage=prefill["messageText"],
            inboundReceivedAt=prefill["receivedAt"],
            pendingHypotheses=[],
        )
    )
    draft_id = created["workspace"]["draft"]["draftId"]
    facade.approve_for_queue(draft_id, _approval_payload(created))

    newer = {
        **conversation,
        "lastMessage": {
            "direction": "recruiter",
            "text": "那您什么时候可以参加线上面试？",
            "externalMessageId": "message_web_new",
            "observedAt": "2026-08-01T10:05:00+00:00",
        },
    }
    store.record_inbox_snapshot(
        {"observedAt": "2026-08-01T10:05:00+00:00", "conversations": [newer]}
    )

    replies = store.list_reply_queue()
    old = next(item for item in replies if item["communication_draft_id"] == draft_id)
    assert old["status"] == "superseded"
    assert any(item["status"] == "needs_draft" for item in replies)
    assert facade.workspace(draft_id=draft_id)["workspace"]["executionBridge"][
        "status"
    ] == "superseded"


def test_strict_requests_reject_unknown_fields_and_malformed_values(
    facade: CandidateCommunicationWebFacade,
) -> None:
    with pytest.raises(ValueError, match="未知字段"):
        facade.save_draft(_save_payload(secretPath=RAW_PATH))
    with pytest.raises(ValueError, match="必须是数组"):
        facade.save_draft(_save_payload(pendingHypotheses=RAW_HYPOTHESIS))
    with pytest.raises(ValueError, match="格式无效"):
        facade.save_draft(_save_payload(conversationKey="../private/conversation"))
    with pytest.raises(ValueError, match="不能超过4000"):
        facade.save_draft(_save_payload(inboundMessage="x" * 4001))


def test_draft_projection_is_four_part_auditable_and_private_by_default(
    facade: CandidateCommunicationWebFacade,
) -> None:
    response = facade.save_draft(_save_payload())
    current = response["workspace"]
    assert response["emptyState"] is False
    assert [item["key"] for item in current["version"]["content"]["structure"]] == [
        "direct_response",
        "related_evidence",
        "company_connection",
        "light_question",
    ]
    assert current["version"]["content"]["hypothesisReview"] == {
        "count": 1,
        "items": [
            {
                "reference": "pending-hypothesis-1",
                "status": "awaiting_user_confirmation",
                "includedInBody": False,
                "textExposed": False,
            }
        ],
    }
    assert current["version"]["content"]["candidateClaimReferences"][0][
        "confirmedAtomicClaim"
    ] is True
    assert current["version"]["requirementReferences"][0]["candidateFact"] is False
    assert {item["kind"] for item in current["handoffs"]} == {
        "requirement",
        "learning",
    }
    assert all(item["externalWrite"] is False for item in current["events"])
    assert current["version"]["qualityAudit"]["naturalnessScore"] >= 0
    assert current["version"]["researchReferences"][0]["sourceUrl"] == (
        "https://official.example/products"
    )
    private_reference = next(
        item
        for item in current["availableReferences"]["researchEvidence"]
        if item["evidenceId"] == "research:web-private-looking"
    )
    assert private_reference["sourceUrl"] == ""
    sensitive = next(
        item
        for item in current["availableReferences"]["candidateClaims"]
        if item["claimId"] == "claim:web-contact"
    )
    assert sensitive["statement"].startswith("已确认的敏感候选人声明")
    assert sensitive["sensitiveFields"] == ["contact_details"]
    _assert_public(response)


def test_regenerate_edit_and_version_history_reaudit_with_cas(
    facade: CandidateCommunicationWebFacade,
) -> None:
    created = facade.save_draft(_save_payload())
    draft_id = created["workspace"]["draft"]["draftId"]
    regenerated = facade.regenerate_draft(
        draft_id,
        {
            "expectedRevision": 1,
            "inboundMessage": RAW_INBOUND,
            "tone": "traditional_industry_intelligent",
            "selectedCandidateClaimIds": ["claim:web-python"],
            "selectedResearchEvidenceIds": ["research:web-public"],
            "pendingHypotheses": [RAW_HYPOTHESIS],
        },
    )
    assert regenerated["workspace"]["draft"]["revision"] == 2
    edited = facade.edit_draft(
        draft_id,
        {
            "expectedRevision": 2,
            "inboundMessage": RAW_INBOUND,
            "tone": "concise_direct",
            "directResponse": "您好，可以，我先说明最相关的信息。",
            "lightQuestion": "您更希望我展开实现方法还是验证过程？",
            "selectedCandidateClaimIds": ["claim:web-python"],
            "selectedResearchEvidenceIds": ["research:web-public"],
            "confirmedSensitiveFields": [],
            "pendingHypotheses": [RAW_HYPOTHESIS],
        },
    )
    current = edited["workspace"]
    assert current["draft"]["revision"] == 3
    assert [item["versionNumber"] for item in current["versions"]] == [1, 2, 3]
    assert current["version"]["changeKind"] == "user_edit"
    assert "naturalnessScore" in current["version"]["qualityAudit"]
    assert "matchedTemplateFingerprint" in current["version"]["qualityAudit"]
    with pytest.raises((RuntimeError, ValueError)):
        facade.regenerate_draft(
            draft_id,
            {
                "expectedRevision": 1,
                "inboundMessage": RAW_INBOUND,
                "tone": "concise_direct",
            },
        )
    _assert_public(edited)


def test_approval_preview_is_read_only_then_queue_approval_never_sends(
    facade: CandidateCommunicationWebFacade,
) -> None:
    created = facade.save_draft(_save_payload(pendingHypotheses=[]))
    draft_id = created["workspace"]["draft"]["draftId"]
    request = _approval_payload(created)
    preview = facade.approve_queue_preview(draft_id, request)
    assert preview["canApprove"] is True
    assert preview["wouldSendNow"] is False
    assert preview["externalWrite"] is False
    assert preview["nextStatus"] == "awaiting_unified_executor"
    before = facade.workspace(draft_id=draft_id)
    assert before["workspace"]["draft"]["status"] == "local_draft"
    assert before["workspace"]["queue"] is None
    approved = facade.approve_for_queue(draft_id, request)
    assert approved["workspace"]["draft"]["status"] == "approved_for_queue"
    assert approved["workspace"]["queue"]["status"] == (
        "awaiting_unified_executor"
    )
    assert approved["workspace"]["queue"]["externalWrite"] is False
    _assert_public(approved)


def test_sensitive_edit_requires_confirmation_and_masks_value(
    facade: CandidateCommunicationWebFacade,
) -> None:
    message = "请发一下你的手机号。"
    created = facade.save_draft(
        _save_payload(
            conversationKey="conversation:web-sensitive",
            inboundMessageId="message:web-sensitive",
            inboundMessage=message,
            selectedCandidateClaimIds=["claim:web-contact"],
            pendingHypotheses=[],
        )
    )
    draft_id = created["workspace"]["draft"]["draftId"]
    assert created["workspace"]["version"]["content"][
        "candidateClaimReferences"
    ] == []
    edited = facade.edit_draft(
        draft_id,
        {
            "expectedRevision": 1,
            "inboundMessage": message,
            "tone": "concise_direct",
            "directResponse": "您好，这项信息已经完成本人核对。",
            "lightQuestion": "您还需要我补充哪一项信息？",
            "selectedCandidateClaimIds": ["claim:web-contact"],
            "selectedResearchEvidenceIds": ["research:web-public"],
            "confirmedSensitiveFields": ["contact_details"],
        },
    )
    content = edited["workspace"]["version"]["content"]
    assert content["requiredConfirmations"] == [
        {"field": "contact_details", "confirmed": True}
    ]
    assert content["bodyContainsMaskedSensitiveValues"] is True
    assert content["candidateClaimReferences"][0]["sensitiveValueMasked"] is True
    assert RAW_PHONE not in json.dumps(edited, ensure_ascii=False)


def test_style_profile_learns_only_explicit_sample_without_returning_raw_text(
    facade: CandidateCommunicationWebFacade,
) -> None:
    sample = f"您好，这是本人主动提供的表达样本。{RAW_EMAIL} {RAW_PATH}"
    response = facade.save_style_sample({"text": sample})
    assert response["styleProfile"]["sampleCount"] == 1
    assert response["styleProfile"]["allowedSources"] == [
        "user_provided",
        "approved_history",
    ]
    assert sample not in json.dumps(response, ensure_ascii=False)
    _assert_public(response)
