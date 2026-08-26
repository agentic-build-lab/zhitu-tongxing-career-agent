from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import sqlite3
from threading import Barrier

import pytest

from desktop_reply_agent.career_models import CompanyResearchEvidence, JobOpportunity
from desktop_reply_agent.career_read_only_reader import ReadOnlyCareerRepository
from desktop_reply_agent.career_store import CAREER_SCHEMA_VERSION, CareerRepository
from desktop_reply_agent.candidate_communication_schema import (
    rollback_candidate_communication_schema_v19,
)
from desktop_reply_agent.candidate_interview_schedule_schema import (
    rollback_candidate_interview_schedule_schema_v20,
)
from desktop_reply_agent.candidate_platform_capability_schema import (
    rollback_candidate_platform_capability_schema_v21,
)
from desktop_reply_agent.company_research_v2_models import (
    CompanyEntity,
    CompanyResearchConflict,
    CompanyResearchDimensionState,
    CompanyResearchEvidenceV2,
    CompanyResearchRun,
    INDEPENDENT_SOURCE_CATEGORIES,
    OpportunityEntityBinding,
    RESEARCH_DIMENSION_WEIGHTS,
    RegisteredAddress,
)
from desktop_reply_agent.company_research_v2_repository import (
    CompanyResearchV2FingerprintConflictError,
    CompanyResearchV2PolicyError,
    CompanyResearchV2VersionConflictError,
)
from desktop_reply_agent.company_research_v2_schema import (
    apply_company_research_v2_schema_v14,
    rollback_company_research_v2_schema_v14,
)
from desktop_reply_agent.source_document_lifecycle_schema import (
    rollback_source_document_lifecycle_schema_v15,
)
from desktop_reply_agent.source_document_multimodal_schema import (
    rollback_source_document_multimodal_schema_v16,
)
from desktop_reply_agent.candidate_contribution_hypothesis_schema import (
    rollback_candidate_contribution_hypothesis_schema_v17,
)
from desktop_reply_agent.resume_product_schema import (
    rollback_resume_product_schema_v18,
)


def _rollback_post_v18(connection: sqlite3.Connection) -> None:
    if int(connection.execute("PRAGMA user_version").fetchone()[0]) == 21:
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase=(
                "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
            ),
        )
    if int(connection.execute("PRAGMA user_version").fetchone()[0]) == 20:
        rollback_candidate_interview_schedule_schema_v20(
            connection,
            allow_data_loss=True,
        )
    if int(connection.execute("PRAGMA user_version").fetchone()[0]) == 19:
        rollback_candidate_communication_schema_v19(
            connection,
            allow_data_loss=True,
        )


def _repository(tmp_path) -> tuple[CareerRepository, object]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    return repository, repository.company_research_v2()


def _verified_entity(
    v2,
    *,
    entity_id: str = "entity_example",
    domain: str = "example.com",
) -> CompanyEntity:
    pending = v2.save_entity(
        CompanyEntity(
            entity_id=entity_id,
            legal_name=f"{entity_id} Technology Co., Ltd.",
            aliases=[entity_id, f"{entity_id} Tech"],
            official_domains=[domain],
            registered_address=RegisteredAddress(
                raw_text="No. 1 Example Road",
                country="CN",
                province="Shanghai",
                city="Shanghai",
                district_or_county="Pudong",
            ),
            identity_confidence=95,
            verification_status="pending",
            actor="user",
            source="manual_review",
        ),
        expected_version=0,
    )
    identity_evidence_id = f"identity:{entity_id}"
    v2.save_evidence(
        _evidence(
            identity_evidence_id,
            entity_id=entity_id,
            opportunity_id="",
            dimension="identity",
            source_category="official_regulatory",
            source_family=f"registry:{entity_id}",
        )
    )
    v2.verify_evidence_set([identity_evidence_id], actor="user")
    return v2.save_entity(
        replace(
            pending,
            verification_status="verified",
            verification_evidence_ids=[identity_evidence_id],
        ),
        expected_version=pending.version,
    )


def _save_opportunity(repository: CareerRepository, opportunity_id: str) -> None:
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id,
            company_name="Example Technology",
            job_title="AI Engineer",
        )
    )


def _evidence(
    evidence_id: str,
    *,
    entity_id: str = "entity_example",
    opportunity_id: str = "job_example",
    dimension: str = "business_product_customer",
    source_category: str = "official_regulatory",
    source_family: str | None = None,
    content_hash: str = "",
    stance: str = "neutral",
    criticality: str = "normal",
    conclusion_id: str = "",
    origin_kind: str = "source_document",
    anonymous: bool = False,
) -> CompanyResearchEvidenceV2:
    family = source_family or f"family:{evidence_id}"
    family_host = sha256(family.encode("utf-8")).hexdigest()[:16]
    effective_content_hash = content_hash
    if not effective_content_hash and (
        stance == "negative" or criticality in {"major", "critical"}
    ):
        effective_content_hash = sha256(
            f"captured:{evidence_id}".encode("utf-8")
        ).hexdigest()
    return CompanyResearchEvidenceV2(
        evidence_id=evidence_id,
        entity_id=entity_id,
        opportunity_id=opportunity_id,
        summary=f"Evidence summary for {evidence_id}",
        source_url=f"https://source-{family_host}.example/{evidence_id}",
        source_title=f"Source {evidence_id}",
        source_family=family,
        dimension=dimension,
        source_category=source_category,
        source_tier=(
            "community"
            if source_category == "employee_review_interview"
            else "primary"
            if source_category == "official_regulatory"
            else "secondary"
        ),
        confidence=90,
        stance=stance,
        relation="supporting",
        criticality=criticality,
        conclusion_id=conclusion_id,
        origin_kind=origin_kind,
        anonymous=anonymous,
        content_hash=effective_content_hash,
    )


def _bind_verified(v2, entity: CompanyEntity, opportunity_id: str, *, expected_version: int = 0):
    evidence_id = f"binding_identity:{entity.entity_id}:{opportunity_id}"
    v2.save_evidence(
        _evidence(
            evidence_id,
            entity_id=entity.entity_id,
            opportunity_id=opportunity_id,
            dimension="identity",
            source_category="company_first_party",
        )
    )
    v2.verify_evidence_set([evidence_id], actor="user")
    return v2.bind_opportunity(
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
        expected_version=expected_version,
    )


def _save_and_verify(v2, item: CompanyResearchEvidenceV2) -> CompanyResearchEvidenceV2:
    v2.save_evidence(item)
    return v2.verify_evidence_set([item.evidence_id], actor="user")[0]


def test_v14_company_schema_is_integrated_in_v15_store(tmp_path) -> None:
    repository, v2 = _repository(tmp_path)

    report = repository.integrity_report()

    assert CAREER_SCHEMA_VERSION >= 18
    assert report["schemaVersion"] == CAREER_SCHEMA_VERSION
    assert report["healthy"] is True
    assert report["companyResearchV2"]["healthy"] is True
    assert set(report["companyResearchV2"]["tableCounts"]) == {
        "company_entities",
        "opportunity_company_entity_bindings",
        "company_research_runs_v2",
        "company_research_evidence_v2",
        "company_research_conflicts_v2",
        "company_research_dimension_states_v2",
        "company_360_snapshots_v2",
        "company_research_v2_audit_events",
    }
    assert v2.health_report()["invariants"]["legacyUnsafe"] == 0


def test_pre_release_v14_without_research_topic_is_repaired_atomically(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    v2 = repository.company_research_v2()
    _verified_entity(v2)
    v2.save_evidence(
        _evidence(
            "pre_topic_evidence",
            dimension="business_product_customer",
            source_category="company_first_party",
        )
    )
    with sqlite3.connect(database_path) as connection:
        rollback_candidate_platform_capability_schema_v21(
            connection,
            allow_data_loss=True,
            authorization_phrase=(
                "ROLLBACK_CANDIDATE_PLATFORM_CAPABILITY_V21_TO_V20"
            ),
        )
        connection.execute(
            """
            UPDATE company_research_evidence_v2
            SET payload_json = json_remove(payload_json, '$.research_topic'),
                fingerprint = ?
            WHERE evidence_id = 'pre_topic_evidence'
            """,
            ("a" * 64,),
        )
        connection.execute(
            "ALTER TABLE company_research_evidence_v2 DROP COLUMN research_topic"
        )
        connection.execute("PRAGMA user_version = 14")

    reopened = CareerRepository(database_path)
    repaired = reopened.company_research_v2().get_evidence("pre_topic_evidence")

    assert repaired is not None
    assert repaired.research_topic == "company_business"
    assert reopened.integrity_report()["companyResearchV2"]["invariants"][
        "invalidResearchTopics"
    ] == 0
    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            """
            SELECT research_topic, payload_json, fingerprint
            FROM company_research_evidence_v2
            WHERE evidence_id = 'pre_topic_evidence'
            """
        ).fetchone()
    assert row[0] == "company_business"
    assert json.loads(row[1])["research_topic"] == "company_business"
    assert row[2] == repaired.fingerprint()


def test_v14_migrates_legacy_evidence_pending_unbound_without_guessing_entity(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    _save_opportunity(repository, "legacy_job")
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="legacy_verified_label",
            opportunity_id="legacy_job",
            category="company_stage",
            source_url="https://legacy.example/company",
            source_title="Legacy source",
            summary="Legacy row previously carried a verified label.",
            confidence=90,
            claim_type="verified_fact",
            source_type="government_registry",
            source_tier="primary",
            scope="job",
        )
    )
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="legacy_unsafe_metadata",
            opportunity_id="legacy_job",
            category="employee_review",
            source_url="https://user:demo@example.com/private",
            source_title="Unsafe\nlegacy title",
            summary="Legacy metadata must be quarantined without leaking credentials.",
            confidence=65,
            source_type="employee_review",
            source_tier="community",
            published_at="2026-07-01",
            content_hash="z" * 64,
            scope="job",
        )
    )
    with sqlite3.connect(database_path) as connection:
        _rollback_post_v18(connection)
        rollback_resume_product_schema_v18(
            connection,
            allow_data_loss=True,
        )
        rollback_candidate_contribution_hypothesis_schema_v17(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_multimodal_schema_v16(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_lifecycle_schema_v15(
            connection,
            allow_data_loss=True,
        )
        rollback_company_research_v2_schema_v14(connection, allow_data_loss=True)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 13

    migrated = CareerRepository(database_path)
    evidence = migrated.company_research_v2().get_evidence(
        "legacy_v1:legacy_verified_label"
    )

    assert evidence is not None
    assert evidence.entity_id == ""
    assert evidence.opportunity_id == "legacy_job"
    assert evidence.dimension == "unknown"
    assert evidence.source_category == "unclassified"
    assert evidence.claim_type == "reported_claim"
    assert evidence.verification_status == "pending"
    assert evidence.origin_kind == "legacy_migration"
    unsafe = migrated.company_research_v2().get_evidence(
        "legacy_v1:legacy_unsafe_metadata"
    )
    assert unsafe is not None
    assert unsafe.source_url == "legacy:legacy_unsafe_metadata"
    assert unsafe.source_title == "Unsafe legacy title"
    assert unsafe.published_at == "2026-07-01"
    assert unsafe.content_hash == ""
    assert unsafe.anonymous is True
    assert migrated.company_research_v2().list_entities() == []
    assert migrated.company_research_v2().get_opportunity_binding("legacy_job") is None
    assert migrated.company_research_v2().health_report()["invariants"] == {
        "legacyPendingUnbound": 2,
        "legacyUnsafe": 0,
        "verifiedEmployeeEvidence": 0,
        "invalidVerifiedBindings": 0,
        "openMajorConflicts": 0,
        "staleDimensions": 0,
        "invalidResearchTopics": 0,
        "invalidVerifiedEntityEvidence": 0,
        "nonCanonicalEvidenceSources": 0,
    }
    assert list(
        (tmp_path / "backups").glob(
            f"career_before_v{CAREER_SCHEMA_VERSION}_*.sqlite3"
        )
    )


def test_v14_down_migration_requires_explicit_data_loss_confirmation(tmp_path) -> None:
    database_path = tmp_path / "career.sqlite3"
    CareerRepository(database_path)
    with sqlite3.connect(database_path) as connection:
        with pytest.raises(PermissionError, match="allow_data_loss"):
            rollback_company_research_v2_schema_v14(connection)
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == CAREER_SCHEMA_VERSION
        )
        _rollback_post_v18(connection)
        rollback_resume_product_schema_v18(
            connection,
            allow_data_loss=True,
        )
        rollback_candidate_contribution_hypothesis_schema_v17(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_multimodal_schema_v16(
            connection,
            allow_data_loss=True,
        )
        rollback_source_document_lifecycle_schema_v15(
            connection,
            allow_data_loss=True,
        )
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 14
        rollback_company_research_v2_schema_v14(connection, allow_data_loss=True)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 13
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'company_entities'"
        ).fetchone() is None


def test_v14_ddl_failure_rolls_back_every_new_table() -> None:
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE company_entities(sentinel TEXT NOT NULL)")

    with pytest.raises(sqlite3.OperationalError):
        apply_company_research_v2_schema_v14(connection)

    assert connection.execute(
        "SELECT name FROM sqlite_master WHERE name = 'company_entities'"
    ).fetchone() == ("company_entities",)
    assert connection.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'opportunity_company_entity_bindings'"
    ).fetchone() is None
    connection.close()


def test_company_entity_disambiguation_and_cross_job_share_gate(tmp_path) -> None:
    repository, v2 = _repository(tmp_path)
    _save_opportunity(repository, "job_a")
    _save_opportunity(repository, "job_b")
    pending = v2.save_entity(
        CompanyEntity(
            entity_id="entity_pending",
            legal_name="Same Display Name",
            aliases=["Same"],
            identity_confidence=60,
            verification_status="pending",
            actor="system",
            source="discovery",
        ),
        expected_version=0,
    )
    v2.bind_opportunity(
        OpportunityEntityBinding(
            opportunity_id="job_a",
            entity_id=pending.entity_id,
            entity_version=pending.version,
            binding_status="pending",
            confidence=60,
            actor="system",
            source="discovery",
        ),
        expected_version=0,
    )
    assert v2.shared_entity_for_opportunity("job_a") is None

    verified = _verified_entity(v2)
    for opportunity_id in ("job_a", "job_b"):
        current = v2.get_opportunity_binding(opportunity_id)
        _bind_verified(
            v2,
            verified,
            opportunity_id,
            expected_version=current.version if current else 0,
        )
    assert v2.shared_entity_for_opportunity("job_a").entity_id == "entity_example"
    assert v2.shared_entity_for_opportunity("job_b").stable_identity_key == (
        "official_domain:example.com"
    )

    with pytest.raises(CompanyResearchV2PolicyError, match="already assigned"):
        _verified_entity(v2, entity_id="entity_collision", domain="www.example.com")


def test_verified_binding_rejects_pending_or_historical_entity(tmp_path) -> None:
    repository, v2 = _repository(tmp_path)
    _save_opportunity(repository, "job_example")
    pending = v2.save_entity(
        CompanyEntity(
            entity_id="pending_entity",
            legal_name="Pending Entity",
            identity_confidence=50,
            verification_status="pending",
        ),
        expected_version=0,
    )
    with pytest.raises(CompanyResearchV2PolicyError, match="stable verified"):
        v2.bind_opportunity(
            OpportunityEntityBinding(
                opportunity_id="job_example",
                entity_id=pending.entity_id,
                entity_version=pending.version,
                binding_status="verified",
                confidence=90,
                evidence_ids=["manual:identity"],
            ),
            expected_version=0,
        )

    verified = _verified_entity(v2)
    v2.save_entity(
        replace(verified, aliases=[*verified.aliases, "Updated Alias"]),
        expected_version=verified.version,
    )
    with pytest.raises(CompanyResearchV2PolicyError, match="current stable"):
        v2.bind_opportunity(
            OpportunityEntityBinding(
                opportunity_id="job_example",
                entity_id=verified.entity_id,
                entity_version=verified.version,
                binding_status="verified",
                confidence=95,
                evidence_ids=["identity:entity_example"],
            ),
            expected_version=0,
        )


def test_all_official_domains_participate_in_entity_collision_detection(tmp_path) -> None:
    _, v2 = _repository(tmp_path)
    entity = _verified_entity(v2)
    updated = v2.save_entity(
        replace(
            entity,
            official_domains=["example.com", "products.example.org"],
        ),
        expected_version=entity.version,
    )
    assert updated.version == entity.version + 1

    with pytest.raises(CompanyResearchV2PolicyError, match="already assigned"):
        _verified_entity(
            v2,
            entity_id="overlapping_entity",
            domain="products.example.org",
        )


def test_entity_begin_immediate_cas_allows_only_one_concurrent_update(tmp_path) -> None:
    database_path = tmp_path / "career.sqlite3"
    repository = CareerRepository(database_path)
    entity = _verified_entity(repository.company_research_v2())
    barrier = Barrier(2)

    def update(alias: str) -> str:
        local = CareerRepository(database_path).company_research_v2()
        current = local.get_entity(entity.entity_id)
        assert current is not None
        barrier.wait(timeout=5)
        try:
            local.save_entity(
                replace(current, aliases=[*current.aliases, alias]),
                expected_version=current.version,
                expected_fingerprint=current.fingerprint(),
            )
            return "saved"
        except CompanyResearchV2VersionConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(update, ["Alias A", "Alias B"]))

    assert sorted(results) == ["conflict", "saved"]
    current = repository.company_research_v2().get_entity(entity.entity_id)
    assert current is not None and current.version == entity.version + 1


def test_entity_fingerprint_cas_rejects_stale_semantic_input(tmp_path) -> None:
    _, v2 = _repository(tmp_path)
    entity = _verified_entity(v2)

    with pytest.raises(CompanyResearchV2FingerprintConflictError):
        v2.save_entity(
            replace(entity, aliases=[*entity.aliases, "New Alias"]),
            expected_version=entity.version,
            expected_fingerprint="0" * 64,
        )

    assert v2.get_entity(entity.entity_id).version == entity.version


def test_search_summary_stays_pending_reported_claim(tmp_path) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    item = _evidence("search_summary", origin_kind="search_summary")

    stored = v2.save_evidence(item)

    assert stored.claim_type == "reported_claim"
    assert stored.verification_status == "pending"
    with pytest.raises(CompanyResearchV2PolicyError, match="search summaries remain"):
        v2.verify_evidence_set([item.evidence_id], actor="user")

    with pytest.raises(ValueError, match="search summaries"):
        replace(item, claim_type="verified_fact", verification_status="verified").validate()


def test_detailed_research_topics_and_management_inference_policy(tmp_path) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    public_direction = replace(
        _evidence(
            "management_direction",
            dimension="operations_development",
            source_category="company_first_party",
        ),
        research_topic="management_public_direction",
    )
    stored = v2.save_evidence(public_direction)
    assert stored.research_topic == "management_public_direction"
    assert [
        item.evidence_id
        for item in v2.list_evidence(research_topic="management_public_direction")
    ] == ["management_direction"]

    inference = replace(
        _evidence(
            "management_inference",
            dimension="operations_development",
            source_category="authoritative_news_industry",
        ),
        research_topic="management_public_direction",
        claim_type="model_inference",
    )
    v2.save_evidence(inference)
    with pytest.raises(CompanyResearchV2PolicyError, match="model inferences"):
        v2.verify_evidence_set([inference.evidence_id], actor="user")

    with pytest.raises(ValueError, match="cannot be inferred"):
        replace(
            inference,
            evidence_id="employee_management_inference",
            source_category="employee_review_interview",
            source_tier="community",
        ).validate()
    with pytest.raises(ValueError, match="does not belong"):
        replace(
            public_direction,
            research_topic="interview_written_test",
        ).validate()


def test_employee_review_never_becomes_verified(tmp_path) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    review = _evidence(
        "anonymous_review",
        dimension="culture_employee_review",
        source_category="employee_review_interview",
        anonymous=True,
        stance="negative",
        conclusion_id="culture_negative",
    )
    v2.save_evidence(review)

    with pytest.raises(CompanyResearchV2PolicyError, match="employee/anonymous"):
        v2.verify_evidence_set([review.evidence_id], actor="user")

    assert v2.get_evidence(review.evidence_id).verification_status == "pending"


@pytest.mark.parametrize(
    ("second_family", "second_hash"),
    [
        ("same_article", "2" * 64),
        ("mirror_family_b", "1" * 64),
    ],
)
def test_same_source_family_or_same_content_does_not_cross_verify_negative(
    tmp_path,
    second_family,
    second_hash,
) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    first = _evidence(
        "risk_a",
        dimension="legal_regulatory_risk",
        source_category="official_regulatory",
        source_family="same_article",
        content_hash="1" * 64,
        stance="negative",
        criticality="major",
        conclusion_id="risk_conclusion",
    )
    second = _evidence(
        "risk_b",
        dimension="legal_regulatory_risk",
        source_category="authoritative_news_industry",
        source_family=second_family,
        content_hash=second_hash,
        stance="negative",
        criticality="major",
        conclusion_id="risk_conclusion",
    )
    v2.save_evidence(first)
    v2.save_evidence(second)

    with pytest.raises(CompanyResearchV2PolicyError, match="two independent"):
        v2.verify_evidence_set([first.evidence_id, second.evidence_id], actor="user")


def test_two_independent_categories_and_families_verify_one_negative_conclusion(
    tmp_path,
) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    items = [
        _evidence(
            "risk_official",
            dimension="legal_regulatory_risk",
            source_category="official_regulatory",
            source_family="regulator_case_123",
            content_hash="1" * 64,
            stance="negative",
            criticality="major",
            conclusion_id="risk_case_123",
        ),
        _evidence(
            "risk_news",
            dimension="legal_regulatory_risk",
            source_category="authoritative_news_industry",
            source_family="news_original_reporting_456",
            content_hash="2" * 64,
            stance="negative",
            criticality="major",
            conclusion_id="risk_case_123",
        ),
    ]
    for item in items:
        v2.save_evidence(item)

    verified = v2.verify_evidence_set(
        [item.evidence_id for item in items], actor="user"
    )

    assert {item.verification_status for item in verified} == {"verified"}
    assert {item.claim_type for item in verified} == {"verified_fact"}
    assert v2.health_report()["invariants"]["verifiedEmployeeEvidence"] == 0


def test_contradicting_source_does_not_count_as_negative_conclusion_support(
    tmp_path,
) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    first = _evidence(
        "negative_support",
        dimension="legal_regulatory_risk",
        source_category="official_regulatory",
        stance="negative",
        criticality="major",
        conclusion_id="risk_with_contradiction",
    )
    contradiction = replace(
        _evidence(
            "negative_contradiction",
            dimension="legal_regulatory_risk",
            source_category="authoritative_news_industry",
            stance="negative",
            criticality="major",
            conclusion_id="risk_with_contradiction",
        ),
        relation="contradicting",
    )
    v2.save_evidence(first)
    v2.save_evidence(contradiction)

    with pytest.raises(CompanyResearchV2PolicyError, match="two independent"):
        v2.verify_evidence_set(
            [first.evidence_id, contradiction.evidence_id], actor="user"
        )


def test_ordinary_negative_also_requires_independent_categories(tmp_path) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    negative = _evidence(
        "schedule_negative",
        dimension="compensation_schedule",
        source_category="authoritative_news_industry",
        stance="negative",
        conclusion_id="schedule_conclusion",
    )
    v2.save_evidence(negative)

    with pytest.raises(CompanyResearchV2PolicyError, match="two independent"):
        v2.verify_evidence_set([negative.evidence_id], actor="user")


def test_conflict_lifecycle_is_versioned_and_audited(tmp_path) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    for evidence_id, category in (
        ("direction_positive", "company_first_party"),
        ("direction_negative", "authoritative_news_industry"),
    ):
        v2.save_evidence(
            _evidence(
                evidence_id,
                source_category=category,
                stance="positive" if evidence_id.endswith("positive") else "mixed",
            )
        )
    conflict = v2.save_conflict(
        CompanyResearchConflict(
            conflict_id="conflict_direction",
            entity_id="entity_example",
            dimension="business_product_customer",
            evidence_ids=["direction_positive", "direction_negative"],
            severity="major",
            status="open",
            actor="system",
        ),
        expected_version=0,
    )
    v2.save_dimension_state(
        CompanyResearchDimensionState(
            entity_id="entity_example",
            dimension="business_product_customer",
            state="conflict",
            unresolved_conflict_ids=[conflict.conflict_id],
            actor="system",
        ),
        expected_version=0,
    )

    resolved = v2.resolve_conflict(
        conflict.conflict_id,
        resolution_note="The official filing is newer and directly addresses the claim.",
        selected_evidence_ids=["direction_positive"],
        actor="user",
        expected_version=1,
        expected_fingerprint=conflict.fingerprint(),
    )

    assert resolved.version == 2
    assert resolved.status == "resolved"
    assert v2.list_conflicts("entity_example", open_only=True) == []
    assert {
        item["eventType"] for item in v2.list_audit_events("entity_example")
    } >= {
        "company_research_conflict_saved",
        "company_research_dimension_saved",
    }


def test_research_run_source_matrix_and_state_machine(tmp_path) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    run = v2.create_research_run(
        CompanyResearchRun(
            run_id="run_1",
            entity_id="entity_example",
            source_matrix=sorted(INDEPENDENT_SOURCE_CATEGORIES),
            requested_dimensions=list(RESEARCH_DIMENSION_WEIGHTS),
            query_plan=[
                {
                    "dimension": "identity",
                    "source_category": "official_regulatory",
                    "query": "legal entity registry query",
                }
            ],
        )
    )
    running = v2.update_research_run_status(
        run.run_id,
        status="running",
        expected_version=1,
        expected_fingerprint=run.fingerprint(),
    )
    completed = v2.update_research_run_status(
        run.run_id,
        status="completed",
        expected_version=2,
        expected_fingerprint=running.fingerprint(),
    )

    assert completed.version == 3
    assert completed.started_at
    assert completed.finished_at
    with pytest.raises(CompanyResearchV2PolicyError, match="invalid research run"):
        v2.update_research_run_status(
            run.run_id,
            status="running",
            expected_version=3,
        )


def test_company_360_fixed_weights_readiness_and_major_conflict_gate(tmp_path) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    evidence_by_dimension: dict[str, list[str]] = {}
    non_identity_dimensions = [
        dimension for dimension in RESEARCH_DIMENSION_WEIGHTS if dimension != "identity"
    ]
    for index, dimension in enumerate(non_identity_dimensions):
        if dimension == "legal_regulatory_risk":
            items = [
                _evidence(
                    "legal_official",
                    dimension=dimension,
                    source_category="official_regulatory",
                    source_family="regulator_current_record",
                ),
                _evidence(
                    "legal_industry",
                    dimension=dimension,
                    source_category="authoritative_news_industry",
                    source_family="industry_original_analysis",
                ),
            ]
            for item in items:
                v2.save_evidence(item)
            verified = v2.verify_evidence_set(
                [item.evidence_id for item in items], actor="user"
            )
        else:
            category = (
                "authoritative_news_industry"
                if dimension == "culture_employee_review"
                else "company_first_party"
            )
            verified = [
                _save_and_verify(
                    v2,
                    _evidence(
                        f"dimension_{index}",
                        dimension=dimension,
                        source_category=category,
                    ),
                )
            ]
        evidence_by_dimension[dimension] = [item.evidence_id for item in verified]
        v2.save_dimension_state(
            CompanyResearchDimensionState(
                entity_id="entity_example",
                dimension=dimension,
                state="verified",
                evidence_ids=evidence_by_dimension[dimension],
                actor="system",
            ),
            expected_version=0,
        )

    snapshot = v2.build_company_360_snapshot("entity_example")

    assert snapshot.completion_percent == 100
    assert snapshot.readiness_status == "ready"
    assert snapshot.payload["summary"]["researchBasicComplete"] is True
    assert [item["weight"] for item in snapshot.payload["dimensions"]] == [
        15,
        15,
        15,
        10,
        10,
        10,
        15,
        10,
    ]

    business_ids = evidence_by_dimension["business_product_customer"]
    extra = _evidence(
        "business_conflicting",
        dimension="business_product_customer",
        source_category="authoritative_news_industry",
        stance="mixed",
    )
    v2.save_evidence(extra)
    conflict = v2.save_conflict(
        CompanyResearchConflict(
            conflict_id="major_business_conflict",
            entity_id="entity_example",
            dimension="business_product_customer",
            evidence_ids=[business_ids[0], extra.evidence_id],
            severity="major",
            actor="system",
        ),
        expected_version=0,
    )
    blocked = v2.build_company_360_snapshot("entity_example")
    assert blocked.completion_percent == 100
    assert blocked.readiness_status == "researching"
    assert any(gap["code"] == "major_conflict_open" for gap in blocked.payload["gaps"])

    v2.resolve_conflict(
        conflict.conflict_id,
        resolution_note="Reviewed against the current first-party source.",
        selected_evidence_ids=[business_ids[0]],
        actor="user",
        expected_version=1,
    )
    ready_again = v2.build_company_360_snapshot("entity_example")
    assert ready_again.readiness_status == "ready"
    assert ready_again.version > blocked.version


def test_company_360_identity_failure_forces_zero_and_stale_gets_no_credit(
    tmp_path,
) -> None:
    _, v2 = _repository(tmp_path)
    v2.save_entity(
        CompanyEntity(
            entity_id="entity_pending",
            legal_name="Pending Co.",
            identity_confidence=50,
            verification_status="pending",
        ),
        expected_version=0,
    )
    pending_evidence = _evidence(
        "pending_business",
        entity_id="entity_pending",
        dimension="business_product_customer",
        source_category="company_first_party",
    )
    v2.save_evidence(pending_evidence)
    v2.save_dimension_state(
        CompanyResearchDimensionState(
            entity_id="entity_pending",
            dimension="business_product_customer",
            state="reported",
            evidence_ids=[pending_evidence.evidence_id],
        ),
        expected_version=0,
    )
    assert v2.build_company_360_snapshot("entity_pending").completion_percent == 0

    _verified_entity(v2, entity_id="entity_stale", domain="stale.example")
    stale_evidence = _evidence(
        "stale_business",
        entity_id="entity_stale",
        dimension="business_product_customer",
        source_category="company_first_party",
    )
    v2.save_evidence(stale_evidence)
    now = datetime.now(timezone.utc)
    v2.save_dimension_state(
        CompanyResearchDimensionState(
            entity_id="entity_stale",
            dimension="business_product_customer",
            state="reported",
            evidence_ids=[stale_evidence.evidence_id],
            last_refreshed_at=(now - timedelta(days=40)).isoformat(),
            next_refresh_at=(now - timedelta(days=10)).isoformat(),
        ),
        expected_version=0,
    )
    stale_snapshot = v2.build_company_360_snapshot("entity_stale")
    business = next(
        item
        for item in stale_snapshot.payload["dimensions"]
        if item["dimension"] == "business_product_customer"
    )
    assert business["state"] == "stale"
    assert stale_snapshot.completion_percent == 15


def test_company_research_v2_rejects_credential_urls_and_unclassified_new_rows(
    tmp_path,
) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)

    with pytest.raises(ValueError, match=r"HTTP\(S\)"):
        replace(
            _evidence("credential_url"),
            source_url="https://user:demo@example.com/private",
        ).validate()
    with pytest.raises(ValueError, match="migration-only"):
        replace(_evidence("unclassified"), source_category="unclassified").validate()
    with pytest.raises(CompanyResearchV2PolicyError, match="explicit provisional"):
        v2.save_evidence(
            replace(
                _evidence("unbound_new"),
                entity_id="",
            )
        )


def test_verified_entity_and_binding_reject_unknown_evidence_ids(tmp_path) -> None:
    repository, v2 = _repository(tmp_path)
    pending = v2.save_entity(
        CompanyEntity(
            entity_id="entity_fake_proof",
            legal_name="Fake Proof Co.",
            official_domains=["fake-proof.example"],
            identity_confidence=95,
            verification_status="pending",
        ),
        expected_version=0,
    )
    with pytest.raises(CompanyResearchV2PolicyError, match="verified v2 identity"):
        v2.save_entity(
            replace(
                pending,
                verification_status="verified",
                verification_evidence_ids=["fake"],
            ),
            expected_version=pending.version,
        )

    entity = _verified_entity(v2)
    _save_opportunity(repository, "job_fake_proof")
    with pytest.raises(CompanyResearchV2PolicyError, match="for that opportunity"):
        v2.bind_opportunity(
            OpportunityEntityBinding(
                opportunity_id="job_fake_proof",
                entity_id=entity.entity_id,
                entity_version=entity.version,
                binding_status="verified",
                confidence=95,
                evidence_ids=["fake"],
            ),
            expected_version=0,
        )


def test_declared_source_family_cannot_fake_independent_negative_sources(
    tmp_path,
) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    first = replace(
        _evidence(
            "mirrored_negative_a",
            source_category="official_regulatory",
            source_family="caller_family_a",
            stance="negative",
            conclusion_id="same_negative",
        ),
        source_url="https://mirror.example/report-a",
        content_hash="1" * 64,
    )
    second = replace(
        _evidence(
            "mirrored_negative_b",
            source_category="authoritative_news_industry",
            source_family="caller_family_b",
            stance="negative",
            conclusion_id="same_negative",
        ),
        source_url="https://mirror.example/report-b",
        content_hash="2" * 64,
    )
    stored = [v2.save_evidence(item) for item in (first, second)]

    assert {item.source_family for item in stored} == {"mirror.example"}
    with pytest.raises(CompanyResearchV2PolicyError, match="independent"):
        v2.verify_evidence_set(
            [item.evidence_id for item in stored],
            actor="user",
        )


def test_public_evidence_url_drops_secret_query_parameters_and_fragment(
    tmp_path,
) -> None:
    _, v2 = _repository(tmp_path)
    _verified_entity(v2)
    stored = v2.save_evidence(
        replace(
            _evidence("safe_citation"),
            source_url=(
                "https://Source.Example/report?id=7&access_token=secret"
                "&X-Amz-Signature=signed#private-fragment"
            ),
        )
    )

    assert stored.source_url == "https://source.example/report?id=7"
    snapshot = v2.build_company_360_snapshot("entity_example", persist=False)
    citation = next(
        item
        for item in snapshot.payload["evidence"]
        if item["evidenceId"] == "safe_citation"
    )
    assert citation["sourceUrl"] == "https://source.example/report?id=7"


def test_superseded_evidence_downgrades_dimension_and_identity_completion(
    tmp_path,
) -> None:
    _, v2 = _repository(tmp_path)
    entity = _verified_entity(v2)
    risk_items = [
        _evidence(
            "risk_current_official",
            dimension="legal_regulatory_risk",
            source_category="official_regulatory",
        ),
        _evidence(
            "risk_current_news",
            dimension="legal_regulatory_risk",
            source_category="authoritative_news_industry",
        ),
    ]
    for item in risk_items:
        v2.save_evidence(item)
    verified_risk = v2.verify_evidence_set(
        [item.evidence_id for item in risk_items], actor="user"
    )
    v2.save_dimension_state(
        CompanyResearchDimensionState(
            entity_id=entity.entity_id,
            dimension="legal_regulatory_risk",
            state="verified",
            evidence_ids=[item.evidence_id for item in verified_risk],
        ),
        expected_version=0,
    )
    before = v2.build_company_360_snapshot(entity.entity_id)
    v2.save_evidence(
        replace(
            _evidence(
                "risk_replacement_pending",
                dimension="legal_regulatory_risk",
                source_category="official_regulatory",
            ),
            supersedes_evidence_id="risk_current_official",
        )
    )
    after_risk = v2.build_company_360_snapshot(entity.entity_id)
    risk_dimension = next(
        item
        for item in after_risk.payload["dimensions"]
        if item["dimension"] == "legal_regulatory_risk"
    )
    assert risk_dimension["state"] == "stale"
    assert after_risk.version > before.version

    _save_opportunity(v2.career_repository, "job_identity_superseded")
    _bind_verified(v2, entity, "job_identity_superseded")
    assert v2.shared_entity_for_opportunity("job_identity_superseded") is not None
    replacement = replace(
        _evidence(
            "identity_replacement_actual",
            entity_id=entity.entity_id,
            opportunity_id="",
            dimension="identity",
            source_category="official_regulatory",
        ),
        supersedes_evidence_id=entity.verification_evidence_ids[0],
    )
    v2.save_evidence(replacement)
    after_identity = v2.build_company_360_snapshot(entity.entity_id)
    assert after_identity.completion_percent == 0
    assert v2.shared_entity_for_opportunity("job_identity_superseded") is None


def test_snapshot_cache_expires_at_dimension_refresh_boundary(
    tmp_path,
    monkeypatch,
) -> None:
    import desktop_reply_agent.company_research_v2_repository as repository_module

    _, v2 = _repository(tmp_path)
    entity = _verified_entity(v2)
    item = v2.save_evidence(_evidence("refresh_boundary_evidence"))
    v2.save_dimension_state(
        CompanyResearchDimensionState(
            entity_id=entity.entity_id,
            dimension="business_product_customer",
            state="reported",
            evidence_ids=[item.evidence_id],
            last_refreshed_at="2030-01-01T00:00:00+00:00",
            next_refresh_at="2030-02-01T00:00:00+00:00",
        ),
        expected_version=0,
    )

    class FrozenDateTime(datetime):
        current = datetime(2030, 1, 15, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz is None else cls.current.astimezone(tz)

    monkeypatch.setattr(repository_module, "datetime", FrozenDateTime)
    before = v2.build_company_360_snapshot(entity.entity_id)
    FrozenDateTime.current = datetime(2030, 2, 2, tzinfo=timezone.utc)
    after = v2.build_company_360_snapshot(entity.entity_id)

    assert before.input_fingerprint != after.input_fingerprint
    assert after.version == before.version + 1
    business = next(
        item
        for item in after.payload["dimensions"]
        if item["dimension"] == "business_product_customer"
    )
    assert business["state"] == "stale"


def test_non_persisted_snapshot_supports_verified_read_only_repository(
    tmp_path,
) -> None:
    database_path = tmp_path / "career.sqlite3"
    mutable = CareerRepository(database_path)
    entity = _verified_entity(mutable.company_research_v2())
    mutable.company_research_v2().build_company_360_snapshot(entity.entity_id)

    read_only = ReadOnlyCareerRepository(database_path)
    snapshot = read_only.company_research_v2().build_company_360_snapshot(
        entity.entity_id,
        persist=False,
    )

    assert snapshot.entity_id == entity.entity_id
    assert snapshot.payload["dimensions"][0]["state"] == "verified"
