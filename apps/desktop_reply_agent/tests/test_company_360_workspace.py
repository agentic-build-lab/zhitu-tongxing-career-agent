from __future__ import annotations

from dataclasses import replace
import json

import pytest

from desktop_reply_agent.career_models import (
    CandidateProfile,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.company_360_workspace import (
    Company360WorkspaceService,
    _sanitize_candidate_web_payload,
)
from desktop_reply_agent.company_research_source_matrix import (
    CompanyResearchCollectionService,
    CompanyResearchPlanningService,
    ProviderCollectionResult,
    ProviderEvidenceRecord,
)
from desktop_reply_agent.company_research_v2_models import (
    CompanyEntity,
    CompanyResearchDimensionState,
    CompanyResearchEvidenceV2,
    CompanyResearchRun,
    OpportunityEntityBinding,
)
from desktop_reply_agent.company_research_v2_repository import (
    CompanyResearchV2PolicyError,
)


def _verified_entity(v2, entity_id: str = "entity_workspace") -> CompanyEntity:
    host_id = entity_id.replace("_", "-")
    pending = v2.save_entity(
        CompanyEntity(
            entity_id=entity_id,
            legal_name="Workspace Technology Co., Ltd.",
            official_domains=[f"{host_id}.example"],
            identity_confidence=95,
            verification_status="pending",
            actor="user",
            source="manual_review",
        ),
        expected_version=0,
    )
    evidence_id = f"identity:{entity_id}"
    v2.save_evidence(
        CompanyResearchEvidenceV2(
            evidence_id=evidence_id,
            entity_id=entity_id,
            summary="Official registry identity",
            source_url=f"https://registry-{host_id}.example/record",
            source_title="Registry record",
            source_family="derived",
            dimension="identity",
            source_category="official_regulatory",
            source_tier="primary",
            confidence=95,
        )
    )
    v2.verify_evidence_set([evidence_id], actor="user")
    return v2.save_entity(
        replace(
            pending,
            verification_status="verified",
            verification_evidence_ids=[evidence_id],
        ),
        expected_version=pending.version,
    )


def _save_job(repository: CareerRepository, opportunity_id: str) -> None:
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id=opportunity_id,
            company_name="Workspace Technology",
            job_title=f"AI Engineer {opportunity_id}",
            city="Shanghai",
            salary_text="20-30K",
            source="test_fixture",
            source_url=f"https://jobs.example/{opportunity_id}",
            source_title="Job page",
            jd_text="Build reliable AI systems with Python.",
            role_responsibilities="Build and maintain AI systems.",
        )
    )
    repository.replace_job_requirements(
        opportunity_id,
        [
            JobRequirement(
                requirement_id=f"requirement:{opportunity_id}:python",
                opportunity_id=opportunity_id,
                category="skill",
                canonical_name="Python",
                requirement_text="Proficient in Python",
                importance="required",
                learnability="quick",
                source_kind="jd",
                confidence=95,
            )
        ],
        source_kind="jd",
    )


def _bind_verified(v2, entity: CompanyEntity, opportunity_id: str) -> None:
    host_id = entity.entity_id.replace("_", "-")
    evidence_id = f"binding_identity:{entity.entity_id}:{opportunity_id}"
    v2.save_evidence(
        CompanyResearchEvidenceV2(
            evidence_id=evidence_id,
            entity_id=entity.entity_id,
            opportunity_id=opportunity_id,
            summary="Official recruiting page belongs to the verified entity",
            source_url=f"https://jobs-{host_id}.example/{opportunity_id}",
            source_title="Official recruiting page",
            source_family="derived",
            dimension="identity",
            source_category="company_first_party",
            source_tier="primary",
            confidence=95,
        )
    )
    v2.verify_evidence_set([evidence_id], actor="user")
    v2.bind_opportunity(
        OpportunityEntityBinding(
            opportunity_id=opportunity_id,
            entity_id=entity.entity_id,
            entity_version=entity.version,
            binding_status="verified",
            confidence=95,
            evidence_ids=[evidence_id],
            actor="user",
            source="manual_review",
        ),
        expected_version=0,
    )


class _FakeProvider:
    def __init__(self, provider_id: str, source_kind: str, result) -> None:
        self.provider_id = provider_id
        self.source_kinds = (source_kind,)
        self.result = result
        self.calls = []

    def collect(self, request):
        self.calls.append(request)
        return self.result


class _FakeConversationStore:
    def list_conversations(self, limit=100):
        return [
            {
                "conversation_id": "conversation_bound",
                "opportunity_id": "job_a",
                "platform_id": "fake_platform",
                "recruiter_name": "Recruiter",
                "company_name": "Workspace Technology",
                "job_title": "AI Engineer",
                "status": "active",
                "message_count": 1,
                "last_message_at": "2026-08-01T10:00:00+00:00",
            },
            {
                "conversation_id": "conversation_same_name_unbound",
                "opportunity_id": "",
                "company_name": "Workspace Technology",
                "job_title": "AI Engineer",
            },
        ]

    def list_conversation_messages(self, conversation_id, limit=200):
        return [
            {
                "message_fingerprint": "message_1",
                "direction": "recruiter",
                "message_text": "Can we schedule an interview?",
                "observed_at": "2026-08-01T10:00:00+00:00",
            },
            {
                "message_fingerprint": "message_private_values",
                "direction": "candidate",
                "message_text": (
                    "PRIVATE CANDIDATE CONSTRAINT; "
                    "home address: 123 Secret Street; "
                    "我的详细地址是北京市朝阳区秘密路 7 号；"
                    r" C:\Users\candidate\resume.txt; "
                    " /srv/candidate/private.json; /secret; "
                    "https://user:password@example.com/a?token=abc#fragment "
                    "https://example.com/a?id=1&access_token=secret#fragment"
                ),
                "observed_at": "2026-08-01T10:01:00+00:00",
            },
        ]


def test_candidate_web_payload_redaction_is_recursive_and_preserves_public_company_address(
) -> None:
    sanitized = _sanitize_candidate_web_payload(
        {
            "company": {
                "registeredAddress": {"raw_text": "Public registry address"}
            },
            "nested": {
                "personalConstraints": "must disappear",
                "source_path": r"C:\private\source.pdf",
                "localFile": "/srv/private/source.pdf",
                "privateCandidateLocation": {
                    "addressText": "Secret candidate address",
                    "latitude": 1.0,
                    "longitude": 2.0,
                },
                "list": [
                    {
                        "filePath": "/secret",
                        "text": (
                            "file:///srv/private/a.pdf "
                            "https://user:password@example.com/a?token=abc#frag"
                        ),
                    }
                ],
            },
        }
    )

    assert sanitized["company"]["registeredAddress"] == {
        "raw_text": "Public registry address"
    }
    serialized = json.dumps(sanitized, ensure_ascii=False)
    for forbidden in (
        "personalConstraints",
        "must disappear",
        "source_path",
        "localFile",
        "privateCandidateLocation",
        "addressText",
        "Secret candidate address",
        "latitude",
        "longitude",
        "filePath",
        "/secret",
        "password",
        "token=abc",
        "#frag",
    ):
        assert forbidden not in serialized


def test_source_matrix_plans_all_topics_and_never_infers_authorization(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    entity = _verified_entity(repository.company_research_v2())
    planner = CompanyResearchPlanningService(repository)

    matrix = planner.source_matrix()
    plan = planner.plan(entity.entity_id)

    assert len(plan["requestedTopics"]) == 16
    assert set(matrix["independentSourceCategories"]) == {
        "official_regulatory",
        "company_first_party",
        "recruitment_platform",
        "authoritative_news_industry",
        "employee_review_interview",
    }
    commercial = [
        item
        for item in plan["entries"]
        if item["sourceKind"] == "commercial_registry_aggregator"
    ]
    assert commercial
    assert {item["status"] for item in commercial} == {
        "blocked_authorization"
    }
    labor_api = [
        item
        for item in plan["entries"]
        if item["sourceKind"] == "qichacha_labor_arbitration_api"
    ]
    assert len(labor_api) == 1
    assert labor_api[0]["researchTopic"] == "legal_operational_regulatory_risk"
    assert labor_api[0]["status"] == "blocked_authorization"
    classified = planner.classify_source(
        "company_official_site",
        source_url="https://www.example.com/report?id=7&token=secret#fragment",
    )
    assert classified["sourceUrl"] == "https://www.example.com/report?id=7"
    assert classified["sourceFamily"] == "example.com"


def test_collection_defaults_to_no_provider_and_fake_provider_saves_pending_claims(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    v2 = repository.company_research_v2()
    entity = _verified_entity(v2)
    run = v2.create_research_run(
        CompanyResearchRun(
            run_id="run_fake_provider",
            entity_id=entity.entity_id,
            source_matrix=["company_first_party"],
            requested_dimensions=["business_product_customer"],
            query_plan=[
                {
                    "dimension": "business_product_customer",
                    "research_topic": "company_business",
                    "source_category": "company_first_party",
                    "source_kind": "company_official_site",
                    "authorization_state": "public",
                    "query": "workspace company business",
                }
            ],
        )
    )
    no_provider = CompanyResearchCollectionService(repository).collect_run(run.run_id)
    assert no_provider["state"] == "no_providers"
    assert no_provider["providerCallCount"] == 0
    assert no_provider["networkCallsPerformed"] is False
    assert v2.get_research_run(run.run_id).status == "planned"

    provider = _FakeProvider(
        "fake_company_site",
        "company_official_site",
        ProviderCollectionResult(
            status="completed",
            records=(
                ProviderEvidenceRecord(
                    source_url="https://company.example/about?token=secret",
                    source_title="About company",
                    summary="The company describes its core business.",
                    confidence=85,
                    record_kind="search_summary",
                ),
            ),
        ),
    )
    result = CompanyResearchCollectionService(
        repository,
        providers=[provider],
    ).collect_run(run.run_id)

    assert result["state"] == "completed"
    assert result["providerCallCount"] == 1
    assert result["networkCallsPerformed"] is True
    assert len(provider.calls) == 1
    evidence = v2.get_evidence(result["savedEvidenceIds"][0])
    assert evidence is not None
    assert evidence.claim_type == "reported_claim"
    assert evidence.verification_status == "pending"
    assert evidence.source_url == "https://company.example/about"
    assert evidence.source_kind == "company_official_site"
    assert evidence.provider_id == "fake_company_site"
    assert evidence.supplementary_only is False


def test_provider_blocking_does_not_claim_a_network_call_and_ids_are_bounded(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    v2 = repository.company_research_v2()
    entity = _verified_entity(v2)
    run = v2.create_research_run(
        CompanyResearchRun(
            run_id="run_authorization_block",
            entity_id=entity.entity_id,
            source_matrix=["official_regulatory"],
            requested_dimensions=["identity"],
            query_plan=[
                {
                    "dimension": "identity",
                    "research_topic": "company_identity",
                    "source_category": "official_regulatory",
                    "source_kind": "commercial_registry_aggregator",
                    "authorization_state": "blocked_authorization",
                    "query": "company identity",
                }
            ],
        )
    )
    provider = _FakeProvider(
        "commercial_fake",
        "commercial_registry_aggregator",
        ProviderCollectionResult(status="completed"),
    )
    result = CompanyResearchCollectionService(
        repository,
        providers=[provider],
    ).collect_run(run.run_id)

    assert result["state"] == "failed"
    assert result["providerCallCount"] == 0
    assert result["networkCallsPerformed"] is False
    assert provider.calls == []
    with pytest.raises(ValueError, match="credential-free"):
        CompanyResearchCollectionService(
            repository,
            providers=[
                _FakeProvider(
                    "https://user:demo@example.com/path",
                    "company_official_site",
                    ProviderCollectionResult(status="completed"),
                )
            ],
        )


def test_invalid_provider_evidence_finishes_run_as_failed_without_secret_storage(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    v2 = repository.company_research_v2()
    entity = _verified_entity(v2)
    run = v2.create_research_run(
        CompanyResearchRun(
            run_id="run_invalid_provider_evidence",
            entity_id=entity.entity_id,
            source_matrix=["company_first_party"],
            requested_dimensions=["business_product_customer"],
            query_plan=[
                {
                    "dimension": "business_product_customer",
                    "research_topic": "company_business",
                    "source_category": "company_first_party",
                    "source_kind": "company_official_site",
                    "authorization_state": "public",
                    "query": "company business",
                }
            ],
        )
    )
    provider = _FakeProvider(
        "company_site_provider",
        "company_official_site",
        ProviderCollectionResult(
            status="completed",
            records=(
                ProviderEvidenceRecord(
                    source_url=(
                        "https://user:demo@example.com/"
                        "about?access_token=secret#fragment"
                    ),
                    source_title="Unsafe result",
                    summary="Must not be stored.",
                ),
            ),
        ),
    )

    result = CompanyResearchCollectionService(
        repository,
        providers=[provider],
    ).collect_run(run.run_id)

    assert result["state"] == "failed"
    assert result["providerCallCount"] == 1
    assert result["networkCallsPerformed"] is True
    assert result["savedEvidenceIds"] == []
    assert result["entries"][0]["errorCode"] == "invalid_provider_evidence"
    assert v2.get_research_run(run.run_id).status == "failed"
    serialized = json.dumps(result, ensure_ascii=False)
    assert "password" not in serialized
    assert "access_token" not in serialized
    assert "secret" not in serialized
    with pytest.raises(ValueError, match="credential-free"):
        CompanyResearchCollectionService(
            repository,
            providers=[
                _FakeProvider(
                    "provider_access_token",
                    "company_official_site",
                    ProviderCollectionResult(status="completed"),
                )
            ],
        )


def test_supplementary_commercial_evidence_cannot_be_the_only_fact_source(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    v2 = repository.company_research_v2()
    entity = _verified_entity(v2)
    supplementary = CompanyResearchEvidenceV2(
        evidence_id="commercial_supplement",
        entity_id=entity.entity_id,
        summary="Commercial aggregation result",
        source_url="https://commercial.example/company",
        source_title="Commercial registry aggregation",
        source_family="derived",
        dimension="business_product_customer",
        source_category="official_regulatory",
        source_kind="commercial_registry_aggregator",
        provider_id="commercial_fake",
        supplementary_only=True,
        source_tier="secondary",
        confidence=90,
        relation="supporting",
        conclusion_id="business_identity_claim",
    )
    v2.save_evidence(supplementary)
    with pytest.raises(CompanyResearchV2PolicyError, match="sole fact source"):
        v2.verify_evidence_set([supplementary.evidence_id], actor="user")

    primary = CompanyResearchEvidenceV2(
        evidence_id="company_primary_claim",
        entity_id=entity.entity_id,
        summary="First-party business description",
        source_url="https://official-company.example/about",
        source_title="Company about page",
        source_family="derived",
        dimension="business_product_customer",
        source_category="company_first_party",
        source_kind="company_official_site",
        provider_id="official_fake",
        source_tier="primary",
        confidence=90,
        relation="supporting",
        conclusion_id="business_identity_claim",
    )
    v2.save_evidence(primary)
    verified = v2.verify_evidence_set(
        [supplementary.evidence_id, primary.evidence_id],
        actor="user",
    )
    assert {item.verification_status for item in verified} == {"verified"}
    with pytest.raises(CompanyResearchV2PolicyError, match="sole fact source"):
        v2.save_dimension_state(
            CompanyResearchDimensionState(
                entity_id=entity.entity_id,
                dimension="business_product_customer",
                state="verified",
                evidence_ids=[supplementary.evidence_id],
            ),
            expected_version=0,
        )
    dimension = v2.save_dimension_state(
        CompanyResearchDimensionState(
            entity_id=entity.entity_id,
            dimension="business_product_customer",
            state="verified",
            evidence_ids=[supplementary.evidence_id, primary.evidence_id],
        ),
        expected_version=0,
    )
    assert dimension.state == "verified"


def test_commercial_source_kind_forces_persisted_supplementary_policy(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    v2 = repository.company_research_v2()
    entity = _verified_entity(v2)
    caller_forged = CompanyResearchEvidenceV2(
        evidence_id="commercial_caller_forged_primary",
        entity_id=entity.entity_id,
        summary="Commercial aggregation result",
        source_url="https://commercial.example/company",
        source_title="Commercial registry aggregation",
        source_family="caller_forged_family",
        dimension="business_product_customer",
        source_category="official_regulatory",
        source_kind="commercial_registry_aggregator",
        provider_id="commercial_fake",
        supplementary_only=False,
        source_tier="secondary",
        confidence=90,
        relation="supporting",
        conclusion_id="business_claim_from_commercial_source",
    )

    stored = v2.save_evidence(caller_forged)

    assert stored.supplementary_only is True
    with repository._connection() as connection:
        row = connection.execute(
            """
            SELECT supplementary_only, payload_json
            FROM company_research_evidence_v2
            WHERE evidence_id = ?
            """,
            (stored.evidence_id,),
        ).fetchone()
    assert int(row["supplementary_only"]) == 1
    assert '"supplementary_only":true' in str(row["payload_json"])
    with pytest.raises(CompanyResearchV2PolicyError, match="sole fact source"):
        v2.verify_evidence_set([stored.evidence_id], actor="user")

    with repository._connection() as connection:
        payload = json.loads(str(row["payload_json"]))
        payload["supplementary_only"] = False
        connection.execute(
            """
            UPDATE company_research_evidence_v2
            SET supplementary_only = 0, payload_json = ?
            WHERE evidence_id = ?
            """,
            (
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                stored.evidence_id,
            ),
        )
    assert v2.health_report()["invariants"][
        "nonCanonicalEvidenceSources"
    ] == 1

    repaired_repository = CareerRepository(repository.path)
    repaired = repaired_repository.company_research_v2().get_evidence(
        stored.evidence_id
    )
    assert repaired is not None
    assert repaired.supplementary_only is True
    assert repaired_repository.company_research_v2().health_report()[
        "invariants"
    ]["nonCanonicalEvidenceSources"] == 0


def test_supplementary_identity_proof_cannot_alone_enable_entity_or_job_sharing(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    v2 = repository.company_research_v2()
    entity = _verified_entity(v2)
    _save_job(repository, "job_supplementary_identity")
    supplementary = v2.save_evidence(
        CompanyResearchEvidenceV2(
            evidence_id="supplementary_identity",
            entity_id=entity.entity_id,
            opportunity_id="job_supplementary_identity",
            summary="Commercial identity aggregation",
            source_url="https://commercial-identity.example/company",
            source_title="Commercial identity aggregation",
            source_family="ignored",
            dimension="identity",
            source_category="official_regulatory",
            source_kind="commercial_registry_aggregator",
            provider_id="commercial_identity_provider",
            source_tier="secondary",
            confidence=90,
            relation="supporting",
            conclusion_id="identity_for_job_supplementary",
        )
    )
    primary = v2.save_evidence(
        CompanyResearchEvidenceV2(
            evidence_id="primary_identity_for_supplement",
            entity_id=entity.entity_id,
            opportunity_id="job_supplementary_identity",
            summary="Official recruiting site identity",
            source_url="https://official-identity.example/jobs",
            source_title="Official recruiting site",
            source_family="ignored",
            dimension="identity",
            source_category="company_first_party",
            source_kind="company_recruiting_site",
            provider_id="official_identity_provider",
            source_tier="primary",
            confidence=95,
            relation="supporting",
            conclusion_id="identity_for_job_supplementary",
        )
    )
    v2.verify_evidence_set(
        [supplementary.evidence_id, primary.evidence_id],
        actor="user",
    )

    with pytest.raises(CompanyResearchV2PolicyError, match="verified v2 identity"):
        v2.save_entity(
            replace(
                entity,
                verification_evidence_ids=[supplementary.evidence_id],
            ),
            expected_version=entity.version,
        )
    with pytest.raises(CompanyResearchV2PolicyError, match="for that opportunity"):
        v2.bind_opportunity(
            OpportunityEntityBinding(
                opportunity_id="job_supplementary_identity",
                entity_id=entity.entity_id,
                entity_version=entity.version,
                binding_status="verified",
                confidence=95,
                evidence_ids=[supplementary.evidence_id],
            ),
            expected_version=0,
        )

    binding = v2.bind_opportunity(
        OpportunityEntityBinding(
            opportunity_id="job_supplementary_identity",
            entity_id=entity.entity_id,
            entity_version=entity.version,
            binding_status="verified",
            confidence=95,
            evidence_ids=[supplementary.evidence_id, primary.evidence_id],
        ),
        expected_version=0,
    )
    assert binding.binding_status == "verified"
    assert v2.shared_entity_for_opportunity(
        "job_supplementary_identity"
    ) is not None


def test_candidate_web_workspace_has_frozen_contract_and_identity_fail_closed(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    _save_job(repository, "job_unverified")
    service = Company360WorkspaceService(repository)

    workspace = service.build_candidate_web_workspace("job_unverified")

    assert workspace["contractVersion"] == "company_360_workspace_v1"
    assert workspace["availability"] == "identity_unverified"
    assert workspace["opportunityContext"]["opportunityId"] == "job_unverified"
    assert workspace["opportunityContext"]["companyName"] == "Workspace Technology"
    assert workspace["opportunityContext"]["jobTitle"] == "AI Engineer job_unverified"
    assert workspace["opportunityContext"]["entityId"].startswith("pending_company_")
    assert workspace["opportunityContext"]["identityStatus"] == "pending"
    assert workspace["opportunityContext"]["identitySharingAllowed"] is False
    assert workspace["opportunityContext"]["reason"] == (
        "cross_job_sharing_blocked_until_identity_is_verified"
    )
    assert [item["opportunityId"] for item in workspace["opportunities"]] == [
        "job_unverified"
    ]
    assert len(workspace["topics"]) == 16
    assert workspace["requirementsIntelligence"]["jobPanel"]["sections"]
    assert workspace["safety"]["externalSearch"] is False
    assert workspace["safety"]["externalWrite"] is False
    assert set(workspace["artifacts"]) == {
        "resumeVersions",
        "firstContactDrafts",
        "conversations",
        "interviewPlans",
    }
    assert service.build_candidate_web_workspace("missing")["availability"] == (
        "not_found"
    )


def test_verified_workspace_shares_only_bound_jobs_and_gates_conversation_content(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    for opportunity_id in ("job_a", "job_b", "job_same_name_unbound"):
        _save_job(repository, opportunity_id)
    v2 = repository.company_research_v2()
    entity = _verified_entity(v2)
    _bind_verified(v2, entity, "job_a")
    _bind_verified(v2, entity, "job_b")
    repository.save_profile(
        CandidateProfile(
            display_name="Private Candidate",
            target_roles=["AI Engineer"],
            skills=["Python"],
            personal_constraints="PRIVATE CANDIDATE CONSTRAINT",
        )
    )
    service = Company360WorkspaceService(
        repository,
        conversation_store=_FakeConversationStore(),
    )

    with repository._connection() as connection:
        writes_before = {
            "snapshots": int(
                connection.execute(
                    "SELECT COUNT(*) FROM company_360_snapshots_v2"
                ).fetchone()[0]
            ),
            "audit": int(
                connection.execute(
                    "SELECT COUNT(*) FROM company_research_v2_audit_events"
                ).fetchone()[0]
            ),
        }

    public = service.build_candidate_web_workspace("job_a")
    private = service.build_candidate_web_workspace(
        "job_a",
        include_candidate_private_content=True,
    )

    assert public["availability"] == "available"
    assert public["opportunityContext"]["identityStatus"] == "verified"
    assert public["opportunityContext"]["identitySharingAllowed"] is True
    assert public["opportunityContext"]["entityId"] == entity.entity_id
    assert public["opportunityContext"]["reason"] == (
        "stable_verified_entity_and_binding"
    )
    assert {item["opportunityId"] for item in public["opportunities"]} == {
        "job_a",
        "job_b",
    }
    assert "job_same_name_unbound" not in {
        item["opportunityId"] for item in public["opportunities"]
    }
    assert public["company"]["entityId"] == entity.entity_id
    assert public["requirementsIntelligence"]["companyPanel"][
        "crossJobRequirementSharing"
    ] is True
    assert [
        item["conversationId"] for item in public["artifacts"]["conversations"]
    ] == ["conversation_bound"]
    assert public["artifacts"]["conversations"][0]["messages"] == []
    assert private["artifacts"]["conversations"][0]["messages"][0][
        "messageText"
    ] == "Can we schedule an interview?"
    private_serialized = str(private)
    for forbidden in (
        "PRIVATE CANDIDATE CONSTRAINT",
        "123 Secret Street",
        "北京市朝阳区秘密路 7 号",
        r"C:\Users\candidate\resume.txt",
        "/srv/candidate/private.json",
        "/secret",
        "password",
        "access_token",
        "fragment",
    ):
        assert forbidden not in private_serialized
    with repository._connection() as connection:
        writes_after = {
            "snapshots": int(
                connection.execute(
                    "SELECT COUNT(*) FROM company_360_snapshots_v2"
                ).fetchone()[0]
            ),
            "audit": int(
                connection.execute(
                    "SELECT COUNT(*) FROM company_research_v2_audit_events"
                ).fetchone()[0]
            ),
        }
    assert writes_after == writes_before
