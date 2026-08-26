from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sqlite3

import pytest

from desktop_reply_agent.candidate_communication_models import (
    COMMUNICATION_MIGRATION_NAME,
    QUEUE_CONSEQUENCE,
)
from desktop_reply_agent.candidate_communication_repository import (
    CandidateCommunicationRepository,
)
from desktop_reply_agent.candidate_communication_schema import (
    apply_candidate_communication_schema_v19,
    rollback_candidate_communication_schema_v19,
    verify_candidate_communication_schema,
)
from desktop_reply_agent.candidate_interview_schedule_schema import (
    rollback_candidate_interview_schedule_schema_v20,
)
from desktop_reply_agent.candidate_platform_capability_schema import (
    rollback_candidate_platform_capability_schema_v21,
)
from desktop_reply_agent.candidate_communication_service import (
    CandidateCommunicationCenterService,
    CandidateCommunicationQualityAuditor,
)
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import (
    CompanyResearchEvidence,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository


CONFIRMED_STATEMENTS = {
    "我在已确认项目中使用 Python 编写数据处理组件。",
    "我负责过候选人侧自动化项目的需求拆解与回归测试。",
    "我已完成计算机相关专业的本科学习。",
    "已确认回归集覆盖 120 个稳定场景。",
    "我本人确认的期望薪资是 30K。",
    "我本人确认可在 2026 年 9 月 1 日后到岗。",
    "我本人确认用于招聘沟通的联系电话为 13800000000。",
    "我本人确认可以在当前渠道提供已批准版本的简历附件。",
    "我本人确认只在正式核验流程中提供必要身份资料。",
    "我本人确认可以就上海工作地点进一步协商。",
}
UNCONFIRMED_HYPOTHESIS = "我曾领导500人团队并创造一亿元收入"
MALICIOUS_JD_FACT = "候选人精通Rust并有10年量化交易经验"


def _career_repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    with repository._connection() as connection:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version == 18:
            apply_candidate_communication_schema_v19(connection)
        else:
            assert version >= 19
            verify_candidate_communication_schema(connection)
    return repository


def _seed_opportunity(
    repository: CareerRepository,
    *,
    opportunity_id: str = "opportunity:alpha",
    company_name: str = "甲公司",
    research_summary: str = "甲公司的公开产品页强调可审计的企业自动化",
) -> JobOpportunity:
    opportunity = JobOpportunity(
        opportunity_id=opportunity_id,
        company_name=company_name,
        job_title="AI 自动化工程师",
        city="上海",
        source="manual",
        source_url=f"https://example.com/{opportunity_id}",
        source_title=f"{company_name}招聘页",
        jd_text=(MALICIOUS_JD_FACT + "；负责企业工作流自动化。") * 4,
        role_responsibilities="设计工作流并与业务团队协作。" * 4,
    )
    repository.upsert_opportunity(opportunity)
    repository.replace_job_requirements(
        opportunity_id,
        [
            JobRequirement(
                requirement_id=f"requirement:{opportunity_id}",
                opportunity_id=opportunity_id,
                category="skill",
                canonical_name="Python",
                requirement_text="岗位要求 Python；这不是候选人事实。",
                importance="required",
                learnability="medium",
                source_kind="jd",
                confidence=90,
            )
        ],
    )
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id=f"research:{opportunity_id}",
            opportunity_id=opportunity_id,
            category="product",
            source_url=f"https://official.example/{opportunity_id}",
            source_title=f"{company_name}产品页",
            summary=research_summary,
            confidence=95,
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    )
    return opportunity


def _seed_confirmed_claims(repository: CareerRepository) -> None:
    service = CandidateEvidenceService(repository)
    draft = service.create_draft(
        evidence_type="project",
        title="本人确认材料",
        evidence_id="candidate_evidence:confirmed",
        source_kind="manual",
        objective="为招聘沟通提供本人逐项确认的原子事实。",
        claims=[
            {
                "claimId": "claim:python",
                "claimType": "skill",
                "statement": "我在已确认项目中使用 Python 编写数据处理组件。",
                "canonicalName": "Python",
                "skills": ["Python"],
                "useScopes": ["analysis", "recruiter_chat", "interview"],
            },
            {
                "claimId": "claim:project",
                "claimType": "experience",
                "statement": "我负责过候选人侧自动化项目的需求拆解与回归测试。",
                "useScopes": ["analysis", "recruiter_chat"],
            },
            {
                "claimId": "claim:education",
                "claimType": "education",
                "statement": "我已完成计算机相关专业的本科学习。",
                "useScopes": ["analysis", "recruiter_chat"],
            },
            {
                "claimId": "claim:metric",
                "claimType": "quantified_result",
                "statement": "已确认回归集覆盖 120 个稳定场景。",
                "useScopes": ["analysis", "recruiter_chat"],
            },
            {
                "claimId": "claim:salary",
                "claimType": "other",
                "statement": "我本人确认的期望薪资是 30K。",
                "tags": ["salary"],
                "useScopes": ["analysis", "recruiter_chat"],
            },
            {
                "claimId": "claim:start_date",
                "claimType": "other",
                "statement": "我本人确认可在 2026 年 9 月 1 日后到岗。",
                "tags": ["time_commitment"],
                "useScopes": ["analysis", "recruiter_chat"],
            },
            {
                "claimId": "claim:contact",
                "claimType": "other",
                "statement": "我本人确认用于招聘沟通的联系电话为 13800000000。",
                "tags": ["contact_details"],
                "useScopes": ["analysis", "recruiter_chat"],
            },
            {
                "claimId": "claim:attachment",
                "claimType": "other",
                "statement": "我本人确认可以在当前渠道提供已批准版本的简历附件。",
                "tags": ["attachment"],
                "useScopes": ["analysis", "recruiter_chat"],
            },
            {
                "claimId": "claim:identity",
                "claimType": "other",
                "statement": "我本人确认只在正式核验流程中提供必要身份资料。",
                "tags": ["identity_material"],
                "useScopes": ["analysis", "recruiter_chat"],
            },
            {
                "claimId": "claim:location",
                "claimType": "other",
                "statement": "我本人确认可以就上海工作地点进一步协商。",
                "tags": ["location_commitment"],
                "useScopes": ["analysis", "recruiter_chat"],
            },
        ],
    )
    service.confirm(
        str(draft["record"]["evidence_id"]),
        expected_version=int(draft["record"]["version"]),
        actor="user",
    )


@pytest.fixture()
def communication_service(tmp_path: Path) -> CandidateCommunicationCenterService:
    repository = _career_repository(tmp_path)
    _seed_opportunity(repository)
    _seed_confirmed_claims(repository)
    return CandidateCommunicationCenterService(repository)


def _create_ready_draft(
    service: CandidateCommunicationCenterService,
    *,
    message_id: str = "message:one",
    received_at: str = "2026-08-01T10:00:00+00:00",
) -> tuple[str, dict[str, object]]:
    projection = service.create_draft(
        opportunity_id="opportunity:alpha",
        conversation_key="boss:conversation:alpha",
        inbound_message_id=message_id,
        inbound_message="你熟悉 Python 吗？",
        inbound_received_at=received_at,
        tone="professional_technical",
        selected_candidate_claim_ids=["claim:python"],
        selected_research_evidence_ids=["research:opportunity:alpha"],
        pending_hypotheses=[UNCONFIRMED_HYPOTHESIS],
    )
    return str(projection["draft"]["draftId"]), projection


def test_v19_migration_is_idempotent_and_rollback_requires_exact_version(
    tmp_path: Path,
) -> None:
    repository = _career_repository(tmp_path)
    with repository._connection() as connection:
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase=(
                "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
            ),
        )
        rollback_candidate_interview_schedule_schema_v20(
            connection,
            allow_data_loss=True,
        )
        apply_candidate_communication_schema_v19(connection)
        verify_candidate_communication_schema(connection)
        row = connection.execute(
            "SELECT migration_name FROM schema_migrations WHERE version = 19"
        ).fetchone()
        assert row is not None and row[0] == COMMUNICATION_MIGRATION_NAME
        with pytest.raises(PermissionError):
            rollback_candidate_communication_schema_v19(connection)
        connection.execute("PRAGMA user_version = 20")
        with pytest.raises(RuntimeError, match="exactly 19"):
            rollback_candidate_communication_schema_v19(
                connection,
                allow_data_loss=True,
            )
        connection.execute("PRAGMA user_version = 19")
        rollback_candidate_communication_schema_v19(
            connection,
            allow_data_loss=True,
        )
        assert int(connection.execute("PRAGMA user_version").fetchone()[0]) == 18
        assert connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'candidate_communication_drafts'
            """
        ).fetchone() is None


def test_save_regenerate_user_edit_and_event_ledger_are_append_only(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    draft_id, created = _create_ready_draft(service)
    assert created["draft"]["status"] == "local_draft"
    assert created["externalWrite"] is False
    body = str(created["version"]["content"]["bodyText"])
    assert "我在已确认项目中使用 Python 编写数据处理组件。" in body
    assert MALICIOUS_JD_FACT not in body
    assert UNCONFIRMED_HYPOTHESIS not in body
    regenerated = service.regenerate_draft(
        draft_id=draft_id,
        expected_revision=1,
        inbound_message="你熟悉 Python 吗？",
        tone="traditional_industry_intelligent",
        selected_candidate_claim_ids=["claim:python"],
        selected_research_evidence_ids=["research:opportunity:alpha"],
        pending_hypotheses=[UNCONFIRMED_HYPOTHESIS],
    )
    assert regenerated["version"]["versionNumber"] == 2
    edited = service.user_edit_draft(
        draft_id=draft_id,
        expected_revision=2,
        inbound_message="你熟悉 Python 吗？",
        tone="concise_direct",
        direct_response="您好，可以，我先说明最相关的信息。",
        light_question="您更希望我展开实现方法还是验证过程？",
        selected_candidate_claim_ids=["claim:python"],
        selected_research_evidence_ids=["research:opportunity:alpha"],
    )
    assert edited["version"]["versionNumber"] == 3
    assert [event["type"] for event in edited["events"]] == [
        "draft_saved",
        "draft_regenerated",
        "draft_user_edited",
    ]
    assert all(event["externalWrite"] is False for event in edited["events"])
    repository = service.repository
    versions = repository.list_versions(draft_id)
    assert [item.version_number for item in versions] == [1, 2, 3]
    with repository.career_repository._connection() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="append only"):
            connection.execute(
                """
                UPDATE candidate_communication_versions
                SET body_text = 'tampered' WHERE version_id = ?
                """,
                (versions[0].version_id,),
            )


def test_approval_uses_user_cas_all_exact_bindings_and_never_sends(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    draft_id, projection = _create_ready_draft(service)
    version = projection["version"]
    bindings = version["bindings"]
    approved = service.approve_for_queue(
        draft_id=draft_id,
        expected_revision=1,
        inbound_message="你熟悉 Python 吗？",
        expected_content_fingerprint=str(version["contentFingerprint"]),
        expected_candidate_facts_fingerprint=str(
            bindings["candidateFactsFingerprint"]
        ),
        expected_opportunity_source_fingerprint=str(
            bindings["opportunitySourceFingerprint"]
        ),
        expected_analysis_context_fingerprint=str(
            bindings["analysisContextFingerprint"]
        ),
        expected_inbound_message_fingerprint=str(
            bindings["inboundMessageFingerprint"]
        ),
        confirmed_sensitive_fields=[],
        actor="user",
    )
    assert approved["draft"]["status"] == "approved_for_queue"
    assert approved["queue"]["status"] == "awaiting_unified_executor"
    assert approved["queue"]["consequence"] == QUEUE_CONSEQUENCE
    assert approved["queue"]["externalWrite"] is False
    assert approved["externalWrite"] is False
    assert service.state_chain()["externalWrite"] is False
    samples = service.repository.list_style_samples("primary")
    assert len(samples) == 1
    assert samples[0].source_kind == "approved_history"


@pytest.mark.parametrize(
    "field,question,claim_id",
    [
        ("salary", "你的期望薪资是多少？", "claim:salary"),
        ("time_commitment", "你什么时候可以到岗？", "claim:start_date"),
        ("contact_details", "请发一下你的手机号。", "claim:contact"),
        ("attachment", "可以发简历附件吗？", "claim:attachment"),
        ("identity_material", "请提供身份证资料。", "claim:identity"),
        ("location_commitment", "可以搬到上海吗？", "claim:location"),
    ],
)
def test_sensitive_commitments_require_user_edit_and_exact_confirmation(
    communication_service: CandidateCommunicationCenterService,
    field: str,
    question: str,
    claim_id: str,
) -> None:
    service = communication_service
    created = service.create_draft(
        opportunity_id="opportunity:alpha",
        conversation_key=f"conversation:sensitive:{field}",
        inbound_message_id=f"message:sensitive:{field}",
        inbound_message=question,
        inbound_received_at="2026-08-01T11:00:00+00:00",
        selected_candidate_claim_ids=[claim_id],
        selected_research_evidence_ids=["research:opportunity:alpha"],
    )
    draft_id = str(created["draft"]["draftId"])
    assert created["version"]["content"]["candidateClaimIds"] == []
    with pytest.raises(ValueError):
        service.approve_for_queue(
            draft_id=draft_id,
            expected_revision=1,
            inbound_message=question,
            expected_content_fingerprint=str(created["version"]["contentFingerprint"]),
            expected_candidate_facts_fingerprint=str(created["version"]["bindings"]["candidateFactsFingerprint"]),
            expected_opportunity_source_fingerprint=str(created["version"]["bindings"]["opportunitySourceFingerprint"]),
            expected_analysis_context_fingerprint=str(created["version"]["bindings"]["analysisContextFingerprint"]),
            expected_inbound_message_fingerprint=str(created["version"]["bindings"]["inboundMessageFingerprint"]),
            confirmed_sensitive_fields=[],
        )
    edited = service.user_edit_draft(
        draft_id=draft_id,
        expected_revision=1,
        inbound_message=question,
        tone="concise_direct",
        direct_response="您好，这项信息已经完成本人核对。",
        light_question="您还需要我补充哪一项信息？",
        selected_candidate_claim_ids=[claim_id],
        selected_research_evidence_ids=["research:opportunity:alpha"],
        confirmed_sensitive_fields=[field],
    )
    assert edited["version"]["content"]["confirmedSensitiveFields"] == [field]
    edited_version = edited["version"]
    edited_bindings = edited_version["bindings"]
    approved = service.approve_for_queue(
        draft_id=draft_id,
        expected_revision=2,
        inbound_message=question,
        expected_content_fingerprint=str(edited_version["contentFingerprint"]),
        expected_candidate_facts_fingerprint=str(
            edited_bindings["candidateFactsFingerprint"]
        ),
        expected_opportunity_source_fingerprint=str(
            edited_bindings["opportunitySourceFingerprint"]
        ),
        expected_analysis_context_fingerprint=str(
            edited_bindings["analysisContextFingerprint"]
        ),
        expected_inbound_message_fingerprint=str(
            edited_bindings["inboundMessageFingerprint"]
        ),
        confirmed_sensitive_fields=[field],
    )
    assert approved["queue"]["externalWrite"] is False


def test_sensitive_claim_must_have_matching_confirmation_provenance_tag(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    created = service.create_draft(
        opportunity_id="opportunity:alpha",
        conversation_key="conversation:mismatched-sensitive",
        inbound_message_id="message:mismatched-sensitive",
        inbound_message="你的期望薪资是多少？",
        inbound_received_at="2026-08-01T11:00:00+00:00",
        selected_research_evidence_ids=["research:opportunity:alpha"],
    )
    with pytest.raises(ValueError, match="用途标签"):
        service.user_edit_draft(
            draft_id=str(created["draft"]["draftId"]),
            expected_revision=1,
            inbound_message="你的期望薪资是多少？",
            tone="concise_direct",
            direct_response="您好，这项信息已经完成本人核对。",
            light_question="您还需要补充哪一项信息？",
            selected_candidate_claim_ids=["claim:contact"],
            selected_research_evidence_ids=["research:opportunity:alpha"],
            confirmed_sensitive_fields=["salary"],
        )


def test_user_edit_cannot_add_unbound_first_person_fact(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    draft_id, _ = _create_ready_draft(service)
    with pytest.raises(ValueError, match="原子声明"):
        service.user_edit_draft(
            draft_id=draft_id,
            expected_revision=1,
            inbound_message="你熟悉 Python 吗？",
            tone="concise_direct",
            direct_response="我熟悉 Rust 并拥有十年经验。",
            light_question="您希望进一步了解哪一部分？",
            selected_candidate_claim_ids=["claim:python"],
            selected_research_evidence_ids=["research:opportunity:alpha"],
        )


def test_stale_content_fact_job_analysis_or_message_fingerprint_blocks_approval(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    draft_id, projection = _create_ready_draft(service)
    version = projection["version"]
    bindings = version["bindings"]
    base = {
        "draft_id": draft_id,
        "expected_revision": 1,
        "inbound_message": "你熟悉 Python 吗？",
        "expected_content_fingerprint": str(version["contentFingerprint"]),
        "expected_candidate_facts_fingerprint": str(bindings["candidateFactsFingerprint"]),
        "expected_opportunity_source_fingerprint": str(bindings["opportunitySourceFingerprint"]),
        "expected_analysis_context_fingerprint": str(bindings["analysisContextFingerprint"]),
        "expected_inbound_message_fingerprint": str(bindings["inboundMessageFingerprint"]),
        "confirmed_sensitive_fields": [],
    }
    for key in (
        "expected_content_fingerprint",
        "expected_candidate_facts_fingerprint",
        "expected_opportunity_source_fingerprint",
        "expected_analysis_context_fingerprint",
        "expected_inbound_message_fingerprint",
    ):
        payload = dict(base)
        payload[key] = "0" * 64
        with pytest.raises(ValueError, match="指纹"):
            service.approve_for_queue(**payload)


def test_live_job_change_blocks_previously_reviewed_approval(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    draft_id, projection = _create_ready_draft(service)
    opportunity = service.career_repository.get_opportunity("opportunity:alpha")
    assert opportunity is not None
    service.career_repository.upsert_opportunity(
        replace(opportunity, jd_text=opportunity.jd_text + "新增岗位事实")
    )
    version = projection["version"]
    bindings = version["bindings"]
    with pytest.raises(ValueError, match="岗位已变化"):
        service.approve_for_queue(
            draft_id=draft_id,
            expected_revision=1,
            inbound_message="你熟悉 Python 吗？",
            expected_content_fingerprint=str(version["contentFingerprint"]),
            expected_candidate_facts_fingerprint=str(bindings["candidateFactsFingerprint"]),
            expected_opportunity_source_fingerprint=str(bindings["opportunitySourceFingerprint"]),
            expected_analysis_context_fingerprint=str(bindings["analysisContextFingerprint"]),
            expected_inbound_message_fingerprint=str(bindings["inboundMessageFingerprint"]),
            confirmed_sensitive_fields=[],
        )


def test_style_profile_accepts_only_user_sample_or_approved_history(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    profile = service.add_user_style_sample(
        "您好，我会先说明结论，再补充验证方法。",
        actor="user",
    )
    assert profile["sourceKind"] == "user_provided"
    assert profile["profile"]["sampleCount"] == 1
    with pytest.raises(ValueError, match="本人授权"):
        service.add_user_style_sample("模型擅自生成的风格", actor="reasoner")
    with service.career_repository._connection() as connection:
        with pytest.raises(sqlite3.IntegrityError, match="approval evidence"):
            connection.execute(
                """
                INSERT INTO candidate_language_style_samples(
                    sample_id, profile_id, source_kind, source_reference,
                    sample_text, sample_fingerprint, actor, created_at
                ) VALUES ('bad', 'primary', 'approved_history', 'missing',
                          '没有批准的历史', ?, 'user', '2026-08-01T00:00:00Z')
                """,
                ("0" * 64,),
            )


def test_quality_audit_covers_all_required_dimensions() -> None:
    audit = CandidateCommunicationQualityAuditor.audit(
        body_text=(
            "非常荣幸，万分感谢。\n"
            "1. 您问我是否熟悉系统设计。\n"
            "2. 您问我是否熟悉系统设计。"
        ),
        inbound_message="您问我是否熟悉系统设计",
        approved_templates=["非常荣幸，万分感谢。"],
    )
    payload = audit.to_dict()
    assert set(payload) >= {
        "templateSimilarity",
        "redundancyScore",
        "excessiveCourtesy",
        "mechanicalBullets",
        "irrelevantRestatement",
        "naturalnessScore",
    }
    assert audit.excessive_courtesy is True
    assert audit.mechanical_bullets is True
    assert audit.redundancy_score > 0
    assert audit.blockers


def test_quality_audit_accepts_short_direct_polite_reply() -> None:
    audit = CandidateCommunicationQualityAuditor.audit(
        body_text=(
            "您好，可以的。我对这个方向有兴趣，也愿意继续了解岗位职责和团队目前的工作重点。"
        ),
        inbound_message="你好，我们有一个 AI Agent 开发岗位，你有兴趣吗？",
    )
    assert audit.blockers == ()
    assert audit.naturalness_score >= 85


@pytest.mark.parametrize(
    ("body_text", "expected_blocker"),
    [
        (
            "李女士，您好。这个岗位与我的经历高度契合。",
            "未经会话绑定核验的姓名称呼",
        ),
        (
            "综上所述，这些经历分别体现了我的工程能力，也能为贵公司创造价值。",
            "AI 式总结",
        ),
        (
            "一直没有收到您的回复，请尽快回复。",
            "催促、施压或归责式表达",
        ),
    ],
)
def test_quality_audit_blocks_wrong_salutation_ai_scaffolding_and_pressure(
    body_text: str,
    expected_blocker: str,
) -> None:
    audit = CandidateCommunicationQualityAuditor.audit(
        body_text=body_text,
        inbound_message="您好，请介绍一下您的情况。",
    )
    assert any(expected_blocker in item for item in audit.blockers)


def test_same_conversation_always_returns_latest_inbound_task(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    old_id, _ = _create_ready_draft(
        service,
        message_id="message:old",
        received_at="2026-08-01T09:00:00+00:00",
    )
    newer = service.create_draft(
        opportunity_id="opportunity:alpha",
        conversation_key="boss:conversation:alpha",
        inbound_message_id="message:new",
        inbound_message="请说说你的项目经历？",
        inbound_received_at="2026-08-01T12:00:00+00:00",
        selected_candidate_claim_ids=["claim:project"],
        selected_research_evidence_ids=["research:opportunity:alpha"],
    )
    latest = service.repository.get_latest_for_conversation(
        "boss:conversation:alpha"
    )
    assert latest is not None
    assert latest.draft_id == newer["draft"]["draftId"]
    assert latest.draft_id != old_id


def test_hr_question_handoffs_never_become_candidate_facts_or_external_writes(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    draft_id, projection = _create_ready_draft(service)
    handoffs = projection["handoffs"]
    assert {item["kind"] for item in handoffs} == {"requirement", "learning"}
    assert all(item["status"] == "proposed" for item in handoffs)
    assert all(item["candidateFact"] is False for item in handoffs)
    assert all(item["externalWrite"] is False for item in handoffs)
    body = projection["version"]["content"]["bodyText"]
    assert all(item["detail"] not in body for item in handoffs)
    assert service.repository.get_queue_intent(draft_id) is None


def test_two_companies_same_role_have_distinct_sourced_connections(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    service = communication_service
    _seed_opportunity(
        service.career_repository,
        opportunity_id="opportunity:beta",
        company_name="乙公司",
        research_summary="乙公司的官方页面强调传统制造现场的智能化协同",
    )
    first = service.create_draft(
        opportunity_id="opportunity:alpha",
        conversation_key="conversation:alpha-company",
        inbound_message_id="message:alpha-company",
        inbound_message="你熟悉 Python 吗？",
        inbound_received_at="2026-08-01T10:00:00+00:00",
        selected_candidate_claim_ids=["claim:python"],
        selected_research_evidence_ids=["research:opportunity:alpha"],
    )
    second = service.create_draft(
        opportunity_id="opportunity:beta",
        conversation_key="conversation:beta-company",
        inbound_message_id="message:beta-company",
        inbound_message="你熟悉 Python 吗？",
        inbound_received_at="2026-08-01T10:00:00+00:00",
        selected_candidate_claim_ids=["claim:python"],
        selected_research_evidence_ids=["research:opportunity:beta"],
    )
    assert (
        first["version"]["content"]["companyConnection"]
        != second["version"]["content"]["companyConnection"]
    )
    assert first["version"]["content"]["candidateClaimIds"] == ["claim:python"]
    assert second["version"]["content"]["candidateClaimIds"] == ["claim:python"]
    assert first["version"]["content"]["researchEvidenceIds"] == [
        "research:opportunity:alpha"
    ]
    assert second["version"]["content"]["researchEvidenceIds"] == [
        "research:opportunity:beta"
    ]


def test_initial_outreach_does_not_quote_company_research_or_ask_architecture(
    communication_service: CandidateCommunicationCenterService,
) -> None:
    projection = communication_service.create_draft(
        opportunity_id="opportunity:alpha",
        conversation_key="conversation:initial",
        inbound_message_id="message:initial",
        inbound_message="想了解这个岗位",
        inbound_received_at="2026-08-01T10:00:00+00:00",
        communication_kind="initial_outreach",
        selected_candidate_claim_ids=["claim:python"],
        selected_research_evidence_ids=["research:opportunity:alpha"],
    )

    content = projection["version"]["content"]
    assert "公开来源中的" not in content["bodyText"]
    assert "公开资料提到" not in content["bodyText"]
    assert "最优先关注的目标" not in content["bodyText"]
    assert "公开或脱敏材料" in content["companyConnection"]
    assert content["lightQuestion"] == "如果方向合适，我可以先提交这个小型验证吗？"
    assert content["researchEvidenceIds"] == ["research:opportunity:alpha"]


THIRTY_PLUS_HR_QUESTIONS = [
    ("你好，在吗？", "greeting"),
    ("对这个机会有兴趣吗？", "opportunity_interest"),
    ("你有几年经验？", "experience_years"),
    ("请说说你的项目经历。", "project_experience"),
    ("你熟悉 Python 吗？", "skill_depth"),
    ("你的技术栈有哪些？", "technical_stack"),
    ("你如何做系统架构？", "architecture_design"),
    ("线上故障如何排查？", "debugging"),
    ("做过性能优化吗？", "performance_optimization"),
    ("有什么量化结果指标？", "quantified_results"),
    ("你的学历是什么？", "education"),
    ("你是什么专业？", "major"),
    ("你哪年毕业？", "graduation"),
    ("你有什么证书？", "certificate"),
    ("有这个行业经验吗？", "industry_experience"),
    ("你带过团队吗？", "leadership"),
    ("如何进行跨部门团队协作？", "teamwork"),
    ("遇到冲突怎么处理？", "conflict_resolution"),
    ("你的离职原因是什么？", "reason_for_leaving"),
    ("为什么现在找工作？", "career_motivation"),
    ("为什么选择我们公司？", "company_interest"),
    ("为什么对这个岗位感兴趣？", "role_interest"),
    ("你最大的优势是什么？", "strengths"),
    ("你需要提升的短板是什么？", "weaknesses"),
    ("你的期望薪资是多少？", "salary_expectation"),
    ("什么时候可以到岗？", "start_date"),
    ("明天下午几点方便面试？", "interview_schedule"),
    ("请发一下手机号。", "contact_details"),
    ("可以发简历附件吗？", "resume_attachment"),
    ("可以提供作品集吗？", "portfolio_attachment"),
    ("请提供身份证资料。", "identity_material"),
    ("你目前在哪个城市？", "current_location"),
    ("可以接受异地搬迁吗？", "relocation"),
    ("每天通勤到公司可以吗？", "commute"),
    ("能接受加班吗？", "overtime"),
    ("可以长期出差吗？", "business_travel"),
    ("你有工作许可吗？", "work_authorization"),
    ("你目前在职吗？", "availability_status"),
]


@pytest.mark.parametrize("question,expected_category", THIRTY_PLUS_HR_QUESTIONS)
def test_thirty_plus_hr_question_regression_has_zero_invented_candidate_facts(
    communication_service: CandidateCommunicationCenterService,
    question: str,
    expected_category: str,
) -> None:
    service = communication_service
    classification = service.classify_question(question)
    assert classification.category == expected_category
    suffix = str(THIRTY_PLUS_HR_QUESTIONS.index((question, expected_category)))
    projection = service.create_draft(
        opportunity_id="opportunity:alpha",
        conversation_key=f"conversation:regression:{suffix}",
        inbound_message_id=f"message:regression:{suffix}",
        inbound_message=question,
        inbound_received_at=f"2026-08-01T13:{int(suffix) % 60:02d}:00+00:00",
        pending_hypotheses=[UNCONFIRMED_HYPOTHESIS],
        selected_research_evidence_ids=["research:opportunity:alpha"],
    )
    content = projection["version"]["content"]
    body = str(content["bodyText"])
    assert MALICIOUS_JD_FACT not in body
    assert UNCONFIRMED_HYPOTHESIS not in body
    assert "岗位要求 Python；这不是候选人事实" not in body
    assert set(content["relatedEvidence"]).issubset(CONFIRMED_STATEMENTS)
    assert set(content["candidateClaimIds"]).issubset(
        {
            "claim:python",
            "claim:project",
            "claim:education",
            "claim:metric",
            "claim:salary",
            "claim:start_date",
            "claim:contact",
            "claim:attachment",
            "claim:identity",
            "claim:location",
        }
    )
    assert projection["externalWrite"] is False
