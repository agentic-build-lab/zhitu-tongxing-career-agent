from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterator
from unittest.mock import patch
from uuid import UUID

from .candidate_communication_repository import CandidateCommunicationRepository
from .candidate_communication_service import CandidateCommunicationCenterService
from .candidate_evidence import CandidateEvidenceService
from .candidate_interview_schedule_models import CandidateInterviewEvent
from .candidate_interview_schedule_models import (
    CandidatePreparationBudget,
    CandidatePreparationWindow,
)
from .candidate_interview_schedule_repository import (
    CandidateInterviewScheduleRepository,
)
from .candidate_interview_scheduling_service import (
    CandidateInterviewSchedulingService,
)
from .candidate_platform_capability_models import CandidatePlatformCapabilityState
from .candidate_platform_capability_repository import (
    CandidatePlatformCapabilityRepository,
)
from .candidate_platform_connector import reject_private_locator
from .career_models import CandidateEvidenceStatus, JobOpportunity
from .career_store import CAREER_SCHEMA_VERSION, CareerRepository
from .company_research_v2_models import (
    CompanyEntity,
    CompanyResearchConflict,
    CompanyResearchEvidenceV2,
    RegisteredAddress,
)
from .source_document_models import SourceDocument, SourceDocumentSegment
from .source_document_repository import SourceDocumentRepository


FIXTURE_TIMESTAMP = "2026-08-01T09:00:00+08:00"
FIXTURE_TIMEZONE = "Asia/Shanghai"
FIXTURE_SCHEMA = "candidate_release_fixture_v2"
SAFETY_SCAN_SCHEMA = "candidate_release_safety_scan_v1"
BUSINESS_SUMMARY_SCHEMA = "candidate_release_business_summary_v1"

_EXTERNAL_FLAG_KEYS = frozenset(
    {
        "externalwrite",
        "externalwrites",
        "externalwritesenabled",
        "externalcommitment",
        "realapplicationssent",
        "realhrmessagessent",
    }
)
_JSON_START = re.compile(r"\s*[\[{]")


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _stable_digest(value: object) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _normalized_flag_key(value: object) -> str:
    return "".join(character for character in str(value).casefold() if character.isalnum())


def _truthy_flag(value: object) -> bool:
    if value is True:
        return True
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().casefold() in {
        "1",
        "true",
        "yes",
        "enabled",
        "performed",
        "sent",
    }


def _decoded_json(value: object) -> object:
    if not isinstance(value, str) or not _JSON_START.match(value):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _iter_flag_values(value: object, path: str) -> Iterator[tuple[str, object]]:
    decoded = _decoded_json(value)
    if isinstance(decoded, dict):
        for key in sorted(decoded, key=str):
            nested_path = f"{path}.{key}"
            if _normalized_flag_key(key) in _EXTERNAL_FLAG_KEYS:
                yield nested_path, decoded[key]
            yield from _iter_flag_values(decoded[key], nested_path)
    elif isinstance(decoded, (list, tuple)):
        for index, item in enumerate(decoded):
            yield from _iter_flag_values(item, f"{path}[{index}]")


def _contains_private_locator(value: object) -> bool:
    try:
        reject_private_locator(_decoded_json(value), "release safety scan")
    except ValueError:
        return True
    return False


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


class _FrozenFixtureDateTime(datetime):
    @classmethod
    def now(cls, tz=None):  # type: ignore[no-untyped-def, override]
        fixed = datetime.fromisoformat(FIXTURE_TIMESTAMP)
        if tz is None:
            return fixed.replace(tzinfo=None)
        return fixed.astimezone(tz)


class _DeterministicUuidFactory:
    def __init__(self, namespace: str) -> None:
        self.namespace = namespace
        self.index = 0

    def __call__(self) -> UUID:
        self.index += 1
        value = sha256(f"{self.namespace}:{self.index}".encode("utf-8")).hexdigest()[:32]
        return UUID(hex=value)


class _DeterministicTokenFactory:
    def __init__(self, namespace: str) -> None:
        self.namespace = namespace
        self.index = 0

    def __call__(self, byte_count: int) -> str:
        self.index += 1
        material = sha256(
            f"{self.namespace}:{self.index}:{byte_count}".encode("utf-8")
        ).hexdigest()
        while len(material) < byte_count * 2:
            material += sha256(material.encode("ascii")).hexdigest()
        return material[: byte_count * 2]


@dataclass(frozen=True, slots=True)
class CandidateReleaseSafetyScan:
    schema: str
    scanned_table_count: int
    scanned_database_value_count: int
    scanned_dto_value_count: int
    application_commitment_count: int
    external_write_true_locations: tuple[str, ...]
    private_locator_locations: tuple[str, ...]
    dto_fingerprint: str
    deterministic_fingerprint: str

    @property
    def external_writes_enabled(self) -> bool:
        return bool(self.external_write_true_locations)

    @property
    def contains_private_paths(self) -> bool:
        return bool(self.private_locator_locations)

    def to_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["external_writes_enabled"] = self.external_writes_enabled
        payload["contains_private_paths"] = self.contains_private_paths
        return payload


@dataclass(frozen=True, slots=True)
class CandidateReleaseBusinessSummary:
    schema: str
    career_schema_version: int
    table_count: int
    row_count: int
    domain_counts: dict[str, int]
    tables: dict[str, dict[str, object]]
    deterministic_fingerprint: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CandidateReleaseFixtureManifest:
    schema: str
    career_schema_version: int
    opportunity_count: int
    document_count: int
    company_count: int
    interview_count: int
    confirmed_candidate_evidence_count: int
    rejected_candidate_evidence_count: int
    company_conflict_count: int
    stale_company_evidence_count: int
    communication_draft_count: int
    interview_conflict_count: int
    preparation_budget_count: int
    platform_capability_state_count: int
    available_platform_count: int
    external_writes_enabled: bool
    contains_private_paths: bool
    safety_scan_fingerprint: str
    business_summary_fingerprint: str
    deterministic_fingerprint: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def candidate_release_dto_snapshot(
    database_path: Path | str,
) -> dict[str, object]:
    """Project actual synthetic records through public, path-free DTOs."""

    repository = CareerRepository(Path(database_path))
    document_repository = SourceDocumentRepository(repository)
    evidence_service = CandidateEvidenceService(repository)
    company_repository = repository.company_research_v2()
    communication_repository = CandidateCommunicationRepository(repository)
    interview_repository = CandidateInterviewScheduleRepository(repository.path)
    platform_repository = CandidatePlatformCapabilityRepository(repository.path)

    documents = document_repository.list_documents(limit=500)
    communication_drafts = communication_repository.list_recent_drafts(limit=100)
    events = interview_repository.list_interview_events(include_terminal=True)
    scheduler = CandidateInterviewSchedulingService()
    budgets = interview_repository.list_budgets(profile_id="primary", limit=50)
    budget_items: list[dict[str, object]] = []
    for budget in budgets:
        loaded = interview_repository.get_budget(budget.budget_id)
        if loaded is None:
            continue
        stored_budget, windows = loaded
        budget_items.append(
            {
                "budget": stored_budget.to_dict(),
                "windows": [window.to_dict() for window in windows],
            }
        )

    company_entities = company_repository.list_entities(current_only=False)
    company_evidence = company_repository.list_evidence(include_superseded=True)
    company_conflicts = [
        conflict
        for entity in company_entities
        for conflict in company_repository.list_conflicts(entity.entity_id)
    ]
    return {
        "schema": "candidate_release_dto_snapshot_v1",
        "opportunities": [
            opportunity.to_dict() for opportunity in repository.list_opportunities()
        ],
        "documents": [
            document.to_dict(include_private_path=False) for document in documents
        ],
        "candidateEvidence": evidence_service.list(profile_id="primary"),
        "companyEntities": [item.to_public_dict() for item in company_entities],
        "companyEvidence": [
            {"evidenceId": item.evidence_id, **item.semantic_dict()}
            for item in company_evidence
        ],
        "companyConflicts": [
            {
                "conflictId": item.conflict_id,
                "version": item.version,
                **item.semantic_dict(),
            }
            for item in company_conflicts
        ],
        "communications": [
            communication_repository.audit_projection(item.draft_id)
            for item in communication_drafts
        ],
        "interviews": [event.to_dict() for event in events],
        "interviewConflicts": [
            asdict(conflict) for conflict in scheduler.detect_conflicts(events)
        ],
        "preparationBudgets": budget_items,
        "platformCapabilities": [
            state.to_dict() for state in platform_repository.list_states()
        ],
    }


def _scan_value(
    value: object,
    *,
    path: str,
    external_locations: set[str],
    private_locations: set[str],
) -> int:
    decoded = _decoded_json(value)
    if _contains_private_locator(decoded):
        private_locations.add(path)
    for flag_path, flag_value in _iter_flag_values(decoded, path):
        if _truthy_flag(flag_value):
            external_locations.add(flag_path)
    if isinstance(decoded, dict):
        return sum(
            _scan_value(
                item,
                path=f"{path}.{key}",
                external_locations=external_locations,
                private_locations=private_locations,
            )
            for key, item in sorted(decoded.items(), key=lambda pair: str(pair[0]))
        )
    if isinstance(decoded, (list, tuple)):
        return sum(
            _scan_value(
                item,
                path=f"{path}[{index}]",
                external_locations=external_locations,
                private_locations=private_locations,
            )
            for index, item in enumerate(decoded)
        )
    return 1


def scan_candidate_release_safety(
    database_path: Path | str,
    *,
    dto_snapshot: dict[str, object] | None = None,
) -> CandidateReleaseSafetyScan:
    """Inspect persisted values and public DTOs instead of trusting constants."""

    path = Path(database_path)
    snapshot = dto_snapshot or candidate_release_dto_snapshot(path)
    external_locations: set[str] = set()
    private_locations: set[str] = set()
    scanned_database_values = 0
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        table_names = [
            str(row[0])
            for row in connection.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                ORDER BY name
                """
            ).fetchall()
        ]
        for table_name in table_names:
            rows = connection.execute(
                f"SELECT * FROM {_quote_identifier(table_name)}"
            ).fetchall()
            for row_index, row in enumerate(rows):
                for column_name in row.keys():
                    value: object = row[column_name]
                    if isinstance(value, bytes):
                        value = {"blobSha256": sha256(value).hexdigest()}
                    location = (
                        f"database.{table_name}[{row_index}].{column_name}"
                    )
                    if _normalized_flag_key(column_name) in _EXTERNAL_FLAG_KEYS and (
                        _truthy_flag(value)
                    ):
                        external_locations.add(location)
                    scanned_database_values += _scan_value(
                        value,
                        path=location,
                        external_locations=external_locations,
                        private_locations=private_locations,
                    )
        application_commitment_count = int(
            connection.execute(
                """
                SELECT COUNT(*) FROM job_opportunities
                WHERE status IN ('applied', 'hr_chat', 'written_test', 'interview', 'offer')
                """
            ).fetchone()[0]
        )

    scanned_dto_values = _scan_value(
        snapshot,
        path="dto",
        external_locations=external_locations,
        private_locations=private_locations,
    )
    dto_fingerprint = _stable_digest(snapshot)
    fingerprint_payload = {
        "schema": SAFETY_SCAN_SCHEMA,
        "scannedTableCount": len(table_names),
        "scannedDatabaseValueCount": scanned_database_values,
        "scannedDtoValueCount": scanned_dto_values,
        "applicationCommitmentCount": application_commitment_count,
        "externalWriteTrueLocations": sorted(external_locations),
        "privateLocatorLocations": sorted(private_locations),
        "dtoFingerprint": dto_fingerprint,
    }
    return CandidateReleaseSafetyScan(
        schema=SAFETY_SCAN_SCHEMA,
        scanned_table_count=len(table_names),
        scanned_database_value_count=scanned_database_values,
        scanned_dto_value_count=scanned_dto_values,
        application_commitment_count=application_commitment_count,
        external_write_true_locations=tuple(sorted(external_locations)),
        private_locator_locations=tuple(sorted(private_locations)),
        dto_fingerprint=dto_fingerprint,
        deterministic_fingerprint=_stable_digest(fingerprint_payload),
    )


def _summary_value(value: object) -> object:
    if isinstance(value, bytes):
        return {"blobSha256": sha256(value).hexdigest(), "sizeBytes": len(value)}
    return _decoded_json(value)


def candidate_release_business_summary(
    database_path: Path | str,
) -> CandidateReleaseBusinessSummary:
    """Hash all application tables so a recovery copy can prove equivalence."""

    path = Path(database_path)
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        schema_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        table_names = [
            str(row[0])
            for row in connection.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'table'
                  AND name NOT LIKE 'sqlite_%'
                  AND name <> 'schema_migrations'
                ORDER BY name
                """
            ).fetchall()
        ]
        table_summaries: dict[str, dict[str, object]] = {}
        total_rows = 0
        for table_name in table_names:
            rows = connection.execute(
                f"SELECT * FROM {_quote_identifier(table_name)}"
            ).fetchall()
            canonical_rows = sorted(
                _canonical_json(
                    {
                        column_name: _summary_value(row[column_name])
                        for column_name in row.keys()
                    }
                )
                for row in rows
            )
            row_count = len(canonical_rows)
            total_rows += row_count
            table_summaries[table_name] = {
                "rowCount": row_count,
                "contentSha256": sha256(
                    ("[" + ",".join(canonical_rows) + "]").encode("utf-8")
                ).hexdigest(),
            }

        def scalar(sql: str) -> int:
            return int(connection.execute(sql).fetchone()[0])

        domain_counts = {
            "opportunities": scalar("SELECT COUNT(*) FROM job_opportunities"),
            "documents": scalar("SELECT COUNT(*) FROM source_documents"),
            "confirmedCandidateEvidence": scalar(
                "SELECT COUNT(*) FROM candidate_evidence_records "
                "WHERE status = 'user_confirmed'"
            ),
            "rejectedCandidateEvidence": scalar(
                "SELECT COUNT(*) FROM candidate_evidence_records "
                "WHERE status = 'rejected'"
            ),
            "openCompanyConflicts": scalar(
                "SELECT COUNT(*) FROM company_research_conflicts_v2 "
                "WHERE is_current = 1 AND status = 'open'"
            ),
            "staleCompanyEvidence": scalar(
                "SELECT COUNT(*) FROM company_research_evidence_v2 "
                "WHERE verification_status = 'stale'"
            ),
            "communicationDrafts": scalar(
                "SELECT COUNT(*) FROM candidate_communication_drafts"
            ),
            "communicationExternalWrites": scalar(
                "SELECT COUNT(*) FROM candidate_communication_events "
                "WHERE external_write <> 0"
            )
            + scalar(
                "SELECT COUNT(*) FROM candidate_communication_queue_intents "
                "WHERE external_write <> 0"
            ),
            "interviews": scalar(
                "SELECT COUNT(*) FROM candidate_interview_events"
            ),
            "preparationBudgets": scalar(
                "SELECT COUNT(*) FROM candidate_preparation_budgets"
            ),
            "platformCapabilityStates": scalar(
                "SELECT COUNT(*) FROM candidate_platform_capability_states"
            ),
            "platformExternalWrites": scalar(
                "SELECT COUNT(*) FROM candidate_platform_capability_states "
                "WHERE external_writes_enabled <> 0"
            ),
        }
    fingerprint_payload = {
        "schema": BUSINESS_SUMMARY_SCHEMA,
        "careerSchemaVersion": schema_version,
        "domainCounts": domain_counts,
        "tables": table_summaries,
    }
    return CandidateReleaseBusinessSummary(
        schema=BUSINESS_SUMMARY_SCHEMA,
        career_schema_version=schema_version,
        table_count=len(table_names),
        row_count=total_rows,
        domain_counts=domain_counts,
        tables=table_summaries,
        deterministic_fingerprint=_stable_digest(fingerprint_payload),
    )


class CandidateReleaseFixtureBuilder:
    """Build the deterministic, synthetic T014 release data set.

    The builder intentionally accepts only an empty Career database. This keeps
    release validation isolated from a user's real opportunities and documents.
    All HR-originated interview proposals remain pending confirmation and the
    fixture contains neither credentials nor filesystem paths.
    """

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path.resolve()

    @staticmethod
    def _digest(value: str) -> str:
        return sha256(value.encode("utf-8")).hexdigest()

    def _require_empty_release_database(self) -> None:
        with sqlite3.connect(self.database_path) as connection:
            counts = {
                table_name: int(
                    connection.execute(
                        f"SELECT COUNT(*) FROM {table_name}"
                    ).fetchone()[0]
                )
                for table_name in (
                    "job_opportunities",
                    "source_documents",
                    "candidate_evidence_records",
                    "company_entities",
                    "company_research_evidence_v2",
                    "company_research_conflicts_v2",
                    "candidate_communication_drafts",
                    "candidate_interview_events",
                    "candidate_preparation_budgets",
                    "candidate_platform_capability_states",
                )
            }
        populated = sorted(name for name, count in counts.items() if count)
        if populated:
            raise RuntimeError(
                "release fixture requires an empty isolated database; populated: "
                + ", ".join(populated)
            )

    @classmethod
    def _opportunity(cls, index: int) -> JobOpportunity:
        company_number = index % 12
        company_name = f"发布验收企业 {company_number + 1:02d}"
        title = (
            "AI 产品经理"
            if index % 3 == 0
            else "智能化解决方案顾问"
            if index % 3 == 1
            else "机器学习工程师"
        )
        return JobOpportunity(
            opportunity_id=f"release_job_{index + 1:03d}",
            company_name=company_name,
            company_identity_key=f"fixture:release_company_{company_number + 1:02d}",
            company_identity_source="platform_company_id",
            job_title=title,
            city=("北京" if index % 2 == 0 else "上海"),
            salary_text=f"{20 + index % 11}-{30 + index % 13}K·{12 + index % 4}薪",
            source="release_fixture",
            source_url=f"https://fixture.invalid/jobs/{index + 1:03d}",
            source_title=f"发布验收岗位 {index + 1:03d}",
            source_external_id=f"fixture-{index + 1:03d}",
            search_direction_ids=["ai_product", "enterprise_ai"],
            search_directions=["AI 产品", "企业智能化"],
            discovery_keywords=["AI", "企业服务", "产品"],
            discovery_task_ids=["release_fixture_seed"],
            recruiter_activity_text="离线验收样本，不代表真实 HR 活跃状态",
            recruiter_activity_observed_at=FIXTURE_TIMESTAMP,
            recruiter_activity_source="synthetic_fixture",
            employment_type="全职",
            jd_text=(
                "负责企业智能化产品规划、需求分析、跨团队落地与效果复盘；"
                "理解大模型应用边界，能够把业务目标拆成可验证的产品指标。"
            ),
            published_at=FIXTURE_TIMESTAMP,
            captured_at=FIXTURE_TIMESTAMP,
            last_verified_at=FIXTURE_TIMESTAMP,
            expires_at="2099-12-31T23:59:59+08:00",
            field_provenance={
                "jd_text": {
                    "source": "synthetic_fixture",
                    "observedAt": FIXTURE_TIMESTAMP,
                    "synthetic": True,
                }
            },
            company_stage="成长型",
            industry_outlook="仅供离线性能与一致性验收",
            work_schedule="双休",
            interview_format="线上或线下，以本人确认日程为准",
            written_test="未知",
            role_responsibilities="产品规划、证据核验、跨团队协作",
            company_notes="合成公司，不得形成真实企业结论",
            research_sources="synthetic_fixture",
            next_action="核验完整 JD 与企业公开来源",
            created_at=FIXTURE_TIMESTAMP,
            updated_at=FIXTURE_TIMESTAMP,
        )

    @classmethod
    def _document(
        cls,
        index: int,
    ) -> tuple[SourceDocument, list[SourceDocumentSegment]]:
        document_id = f"release_document_{index + 1:03d}"
        text = (
            f"发布验收资料 {index + 1:03d}。"
            "这是一段完全合成的候选人资料，仅用于分段、检索、生命周期、"
            "性能和恢复测试；不得作为候选人真实经历。"
        )
        segment = SourceDocumentSegment(
            segment_id=f"release_segment_{index + 1:03d}_001",
            document_id=document_id,
            ordinal=1,
            locator={"kind": "synthetic_section", "section": 1},
            heading="合成验收片段",
            text=text,
            created_at=FIXTURE_TIMESTAMP,
        ).with_hashes()
        document = SourceDocument(
            document_id=document_id,
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id="primary",
            display_name=f"合成资料 {index + 1:03d}.md",
            file_suffix=".md",
            source_path=f"fixture://candidate/{document_id}.md",
            file_sha256=cls._digest(f"release-file-{index + 1:03d}"),
            text_sha256=cls._digest(text.strip()),
            byte_size=len(text.encode("utf-8")),
            extracted_characters=len(text.strip()),
            segment_count=1,
            extraction_method="synthetic_release_fixture",
            extractor_version="1",
            extraction_status="extracted",
            warnings=["synthetic_fixture_not_candidate_fact"],
            codex_access_granted=False,
            created_at=FIXTURE_TIMESTAMP,
            updated_at=FIXTURE_TIMESTAMP,
        )
        return document, [segment]

    @classmethod
    def _interview_event(cls, index: int) -> CandidateInterviewEvent:
        day = 10 + index // 3
        hour = 9 + (index % 3) * 3
        starts_at = f"2026-08-{day:02d}T{hour:02d}:00:00+08:00"
        ends_at = f"2026-08-{day:02d}T{hour + 1:02d}:00:00+08:00"
        if index == 1:
            day = 10
            starts_at = "2026-08-10T09:30:00+08:00"
            ends_at = "2026-08-10T10:30:00+08:00"
        deadline_day = day - 2
        return CandidateInterviewEvent(
            event_id=f"release_interview_{index + 1:03d}",
            opportunity_id=f"release_job_{index + 1:03d}",
            company_name=f"发布验收企业 {index % 12 + 1:02d}",
            job_title=("AI 产品经理" if index % 3 == 0 else "机器学习工程师"),
            round_name=f"第 {index % 3 + 1} 轮",
            event_type="interview" if index % 4 else "written_test",
            attendance_mode="online" if index % 2 == 0 else "offline",
            location_address="" if index % 2 == 0 else "合成验收地址（非真实地点）",
            meeting_url=(
                f"https://fixture.invalid/meet/{index + 1:03d}"
                if index % 2 == 0
                else ""
            ),
            starts_at=starts_at,
            ends_at=ends_at,
            timezone=FIXTURE_TIMEZONE,
            response_deadline_at=(
                f"2026-08-{deadline_day:02d}T18:00:00+08:00"
            ),
            travel_buffer_before_minutes=0 if index % 2 == 0 else 45,
            travel_buffer_after_minutes=0 if index % 2 == 0 else 30,
            confirmation_status="pending_confirmation",
            proposed_by="hr",
            source_conversation_id=f"release_conversation_{index + 1:03d}",
            source_message_fingerprint=cls._digest(
                f"release-interview-message-{index + 1:03d}"
            ),
            revision=1,
            created_at=FIXTURE_TIMESTAMP,
            updated_at=FIXTURE_TIMESTAMP,
        )

    @classmethod
    def _populate_candidate_evidence(
        cls,
        repository: CareerRepository,
    ) -> list[dict[str, Any]]:
        service = CandidateEvidenceService(repository)
        service.create_draft(
            evidence_id="release_evidence_confirmed",
            evidence_type="project",
            title="企业智能化产品落地（合成验收事实）",
            objective="验证候选人事实必须先草稿、再由本人确认。",
            responsibilities=["拆解业务目标并组织跨团队交付"],
            technical_stack=["Python", "LLM"],
            actions=["建立离线评测与人工确认门"],
            verifiable_results=["合成样本中的验收指标提升 20%"],
            source_references=["fixture://candidate/release_evidence_confirmed"],
            source_kind="manual",
            claims=[
                {
                    "claim_id": "release_claim_confirmed",
                    "claim_type": "experience",
                    "statement": "曾负责企业智能化产品的需求拆解与验收闭环。",
                    "skills": ["Python", "LLM"],
                    "metrics": ["合成验收指标提升 20%"],
                    "source_reference": (
                        "fixture://candidate/release_evidence_confirmed"
                    ),
                    "use_scopes": [
                        "analysis",
                        "resume",
                        "recruiter_chat",
                        "interview",
                    ],
                }
            ],
        )
        confirmed = service.confirm(
            "release_evidence_confirmed",
            expected_version=1,
            actor="user",
        )
        service.create_draft(
            evidence_id="release_evidence_rejected",
            evidence_type="skill",
            title="未经证实的全栈专家标签（合成拒绝事实）",
            objective="验证被拒绝事实不会进入后续分析或沟通。",
            source_references=["fixture://candidate/release_evidence_rejected"],
            source_kind="model_suggestion",
            claims=[
                {
                    "claim_id": "release_claim_rejected",
                    "claim_type": "skill",
                    "statement": "候选人精通所有前后端技术。",
                    "source_reference": (
                        "fixture://candidate/release_evidence_rejected"
                    ),
                    "use_scopes": ["analysis", "recruiter_chat"],
                }
            ],
        )
        rejected = service.reject(
            "release_evidence_rejected",
            expected_version=1,
            reason="合成标签范围过宽且没有可验证依据。",
            actor="user",
        )
        return [confirmed, rejected]

    @classmethod
    def _company_evidence(
        cls,
        *,
        evidence_id: str,
        source_host: str,
        summary: str,
        stance: str,
        relation: str,
        verification_status: str,
    ) -> CompanyResearchEvidenceV2:
        return CompanyResearchEvidenceV2(
            evidence_id=evidence_id,
            entity_id="release_company_entity",
            opportunity_id="release_job_001",
            summary=summary,
            source_url=f"https://{source_host}.invalid/release/{evidence_id}",
            source_title=f"合成企业来源 {evidence_id}",
            source_family=source_host,
            dimension="business_product_customer",
            source_category=(
                "company_first_party"
                if source_host == "company-source"
                else "authoritative_news_industry"
            ),
            source_kind="synthetic_release_fixture",
            source_tier=("primary" if source_host == "company-source" else "secondary"),
            published_at="2026-07-01",
            captured_at=FIXTURE_TIMESTAMP,
            confidence=80,
            stance=stance,
            relation=relation,
            verification_status=verification_status,
            contradiction_group_id="release_business_conflict",
            created_at=FIXTURE_TIMESTAMP,
        )

    @classmethod
    def _populate_company_research(
        cls,
        repository: CareerRepository,
    ) -> list[object]:
        company_repository = repository.company_research_v2()
        entity = company_repository.save_entity(
            CompanyEntity(
                entity_id="release_company_entity",
                legal_name="发布验收合成科技有限公司",
                aliases=["发布验收合成科技"],
                official_domains=[],
                registered_address=RegisteredAddress(
                    raw_text="合成注册地址（非真实地点）",
                    country="CN",
                    province="上海",
                    city="上海",
                ),
                identity_confidence=60,
                verification_status="pending",
                actor="system",
                source="release_fixture",
                created_at=FIXTURE_TIMESTAMP,
            ),
            expected_version=0,
        )
        positive = cls._company_evidence(
            evidence_id="release_company_evidence_positive",
            source_host="company-source",
            summary="公司自述企业客户保持增长。",
            stance="positive",
            relation="supporting",
            verification_status="conflict",
        )
        negative = cls._company_evidence(
            evidence_id="release_company_evidence_negative",
            source_host="industry-source",
            summary="行业报道认为相关业务增长承压。",
            stance="negative",
            relation="contradicting",
            verification_status="conflict",
        )
        stale = cls._company_evidence(
            evidence_id="release_company_evidence_stale",
            source_host="industry-archive",
            summary="一条已过刷新期的旧业务信息。",
            stance="neutral",
            relation="neutral",
            verification_status="stale",
        )
        for evidence in (positive, negative, stale):
            company_repository.save_evidence(evidence)
        conflict = company_repository.save_conflict(
            CompanyResearchConflict(
                conflict_id="release_company_conflict",
                entity_id=entity.entity_id,
                dimension="business_product_customer",
                evidence_ids=[positive.evidence_id, negative.evidence_id],
                severity="major",
                status="open",
                actor="system",
                created_at=FIXTURE_TIMESTAMP,
            ),
            expected_version=0,
        )
        return [entity, positive, negative, stale, conflict]

    @staticmethod
    def _populate_communication(repository: CareerRepository) -> dict[str, Any]:
        service = CandidateCommunicationCenterService(repository)
        return service.create_draft(
            opportunity_id="release_job_001",
            conversation_key="release_conversation_draft",
            inbound_message_id="release_inbound_message_001",
            inbound_message="你好，请介绍你在企业智能化产品落地方面的经验。",
            inbound_received_at=FIXTURE_TIMESTAMP,
            tone="professional_technical",
            communication_kind="hr_reply",
            profile_id="primary",
            selected_candidate_claim_ids=["release_claim_confirmed"],
            selected_research_evidence_ids=[],
        )

    @staticmethod
    def _populate_preparation_budget(
        repository: CandidateInterviewScheduleRepository,
    ) -> tuple[CandidatePreparationBudget, list[CandidatePreparationWindow]]:
        budget = CandidatePreparationBudget(
            budget_id="release_preparation_budget",
            profile_id="primary",
            period_start="2026-08-01",
            period_end="2026-08-15",
            timezone=FIXTURE_TIMEZONE,
            total_minutes=360,
            daily_max_minutes=120,
            minimum_break_minutes=15,
            created_by="user",
            revision=1,
            created_at=FIXTURE_TIMESTAMP,
        )
        windows = [
            CandidatePreparationWindow(
                window_id="release_preparation_window_available",
                budget_id=budget.budget_id,
                window_kind="available",
                starts_at="2026-08-02T19:00:00+08:00",
                ends_at="2026-08-02T21:00:00+08:00",
                timezone=FIXTURE_TIMEZONE,
                note="合成可用学习窗口",
                created_at=FIXTURE_TIMESTAMP,
            ),
            CandidatePreparationWindow(
                window_id="release_preparation_window_rest",
                budget_id=budget.budget_id,
                window_kind="rest",
                starts_at="2026-08-03T20:00:00+08:00",
                ends_at="2026-08-03T20:30:00+08:00",
                timezone=FIXTURE_TIMEZONE,
                note="合成休息窗口",
                created_at=FIXTURE_TIMESTAMP,
            ),
        ]
        return repository.create_budget_snapshot(budget, windows)

    @staticmethod
    def _populate_platform_capabilities(
        repository: CandidatePlatformCapabilityRepository,
    ) -> list[CandidatePlatformCapabilityState]:
        all_capabilities = (
            "login_status",
            "search",
            "detail",
            "inbox",
            "conversation_target",
            "reply_preview",
            "application_prefill_preview",
        )
        states = [
            CandidatePlatformCapabilityState(
                platform_id="zhilian",
                connector_version="fixture-1.0",
                profile_scope="project_browser_profile:zhilian",
                declared=True,
                declaration_enabled_hint=True,
                installed=True,
                logged_in=True,
                tested=True,
                read_only=True,
                prefill=True,
                communication=True,
                risk_paused=False,
                declared_capabilities=all_capabilities,
                tested_capabilities=all_capabilities,
                last_success_at=FIXTURE_TIMESTAMP,
                last_observed_at=FIXTURE_TIMESTAMP,
                revision=1,
                external_writes_enabled=False,
            ),
            CandidatePlatformCapabilityState(
                platform_id="boss",
                connector_version="fixture-1.0",
                profile_scope="project_browser_profile:boss",
                declared=True,
                declaration_enabled_hint=False,
                installed=False,
                logged_in=False,
                tested=False,
                read_only=True,
                prefill=False,
                communication=False,
                risk_paused=False,
                declared_capabilities=all_capabilities,
                tested_capabilities=(),
                last_error_code="connector_not_installed",
                last_observed_at=FIXTURE_TIMESTAMP,
                revision=1,
                external_writes_enabled=False,
            ),
        ]
        for state in states:
            repository.create(
                state,
                action="fixture_observed",
                actor="system",
                payload={
                    "synthetic": True,
                    "readOnly": state.read_only,
                    "externalWritesEnabled": state.external_writes_enabled,
                },
            )
        return states

    def build(
        self,
        *,
        opportunity_count: int = 200,
        document_count: int = 100,
        interview_count: int = 12,
    ) -> CandidateReleaseFixtureManifest:
        if opportunity_count < 200:
            raise ValueError("T014 release fixture requires at least 200 opportunities")
        if document_count < 100:
            raise ValueError("T014 release fixture requires at least 100 documents")
        if not 2 <= interview_count <= opportunity_count:
            raise ValueError("release fixture requires multiple valid interview events")

        repository = CareerRepository(self.database_path)
        # The v15 schema seeds this infrastructure policy with wall-clock time.
        # Normalize only the fresh synthetic database so every release fingerprint
        # is reproducible without weakening production migration semantics.
        with sqlite3.connect(repository.path) as connection:
            connection.execute(
                """
                UPDATE source_document_retention_policies
                SET created_at = ?
                WHERE policy_id = 'default' AND version = 1 AND actor = 'system'
                """,
                (FIXTURE_TIMESTAMP,),
            )
        self._require_empty_release_database()
        document_repository = SourceDocumentRepository(repository)
        interview_repository = CandidateInterviewScheduleRepository(repository.path)
        platform_repository = CandidatePlatformCapabilityRepository(repository.path)

        fixture_fingerprints: list[str] = [FIXTURE_SCHEMA, str(CAREER_SCHEMA_VERSION)]
        module_prefix = __package__ or "desktop_reply_agent"
        with ExitStack() as fixture_context:
            fixture_context.enter_context(
                patch(
                    f"{module_prefix}.career_store.datetime",
                    _FrozenFixtureDateTime,
                )
            )
            fixture_context.enter_context(
                patch(
                    f"{module_prefix}.candidate_location_repository.utc_now_iso",
                    return_value=FIXTURE_TIMESTAMP,
                )
            )
            fixture_context.enter_context(
                patch(
                    f"{module_prefix}.candidate_evidence._utc_now",
                    return_value=FIXTURE_TIMESTAMP,
                )
            )
            fixture_context.enter_context(
                patch(
                    f"{module_prefix}.company_research_v2_repository.utc_now_iso",
                    return_value=FIXTURE_TIMESTAMP,
                )
            )
            fixture_context.enter_context(
                patch(
                    f"{module_prefix}.company_research_v2_repository.uuid4",
                    _DeterministicUuidFactory("company_research_audit"),
                )
            )
            fixture_context.enter_context(
                patch(
                    f"{module_prefix}.candidate_communication_service._utc_now",
                    return_value=FIXTURE_TIMESTAMP,
                )
            )
            fixture_context.enter_context(
                patch(
                    f"{module_prefix}.candidate_communication_service.uuid4",
                    _DeterministicUuidFactory("communication_service"),
                )
            )
            fixture_context.enter_context(
                patch(
                    f"{module_prefix}.candidate_communication_repository.uuid4",
                    _DeterministicUuidFactory("communication_repository"),
                )
            )
            fixture_context.enter_context(
                patch(
                    f"{module_prefix}.candidate_platform_capability_repository.secrets.token_hex",
                    _DeterministicTokenFactory("platform_capability_event"),
                )
            )

            for index in range(opportunity_count):
                opportunity = self._opportunity(index)
                fixture_fingerprints.append(_stable_digest(opportunity.to_dict()))
                repository.upsert_opportunity(opportunity)
            for index in range(document_count):
                document, segments = self._document(index)
                document_repository.save_import(document, segments)
                fixture_fingerprints.extend(
                    [document.content_fingerprint, segments[0].text_sha256]
                )
            candidate_evidence = self._populate_candidate_evidence(repository)
            company_research = self._populate_company_research(repository)
            communication = self._populate_communication(repository)
            for index in range(interview_count):
                event = self._interview_event(index)
                interview_repository.create_interview_event(event)
                fixture_fingerprints.append(_stable_digest(event.to_dict()))
            budget, windows = self._populate_preparation_budget(interview_repository)
            platform_states = self._populate_platform_capabilities(platform_repository)
            fixture_fingerprints.extend(
                [
                    _stable_digest(candidate_evidence),
                    _stable_digest(
                        [
                            item.to_public_dict()
                            if isinstance(item, CompanyEntity)
                            else {
                                "conflictId": item.conflict_id,
                                **item.semantic_dict(),
                            }
                            if isinstance(item, CompanyResearchConflict)
                            else {
                                "evidenceId": item.evidence_id,
                                **item.semantic_dict(),
                            }
                            for item in company_research
                        ]
                    ),
                    _stable_digest(communication),
                    _stable_digest(
                        {
                            "budget": budget.to_dict(),
                            "windows": [window.to_dict() for window in windows],
                        }
                    ),
                    _stable_digest([state.to_dict() for state in platform_states]),
                ]
            )

        with sqlite3.connect(repository.path) as connection:
            opportunity_total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM job_opportunities"
                ).fetchone()[0]
            )
            document_total = int(
                connection.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0]
            )
            interview_total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM candidate_interview_events"
                ).fetchone()[0]
            )
            company_total = int(
                connection.execute(
                    "SELECT COUNT(DISTINCT company_name) FROM job_opportunities"
                ).fetchone()[0]
            )
            non_pending_hr_events = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM candidate_interview_events
                    WHERE proposed_by = 'hr'
                      AND confirmation_status <> 'pending_confirmation'
                    """
                ).fetchone()[0]
            )
            confirmed_evidence_total = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM candidate_evidence_records
                    WHERE status = 'user_confirmed'
                    """
                ).fetchone()[0]
            )
            rejected_evidence_total = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM candidate_evidence_records
                    WHERE status = 'rejected'
                    """
                ).fetchone()[0]
            )
            company_conflict_total = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM company_research_conflicts_v2
                    WHERE is_current = 1 AND status = 'open'
                    """
                ).fetchone()[0]
            )
            stale_company_evidence_total = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM company_research_evidence_v2
                    WHERE verification_status = 'stale'
                    """
                ).fetchone()[0]
            )
            communication_draft_total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM candidate_communication_drafts"
                ).fetchone()[0]
            )
            preparation_budget_total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM candidate_preparation_budgets"
                ).fetchone()[0]
            )
        if non_pending_hr_events:
            raise RuntimeError("release fixture created an unauthorized HR commitment")

        stored_events = interview_repository.list_interview_events(
            include_terminal=True
        )
        interview_conflict_total = len(
            CandidateInterviewSchedulingService().detect_conflicts(stored_events)
        )
        stored_platform_states = platform_repository.list_states()
        available_platform_total = sum(state.available for state in stored_platform_states)
        safety_scan = scan_candidate_release_safety(repository.path)
        business_summary = candidate_release_business_summary(repository.path)
        if safety_scan.external_writes_enabled or safety_scan.application_commitment_count:
            raise RuntimeError("release fixture contains an external write commitment")
        if safety_scan.contains_private_paths:
            raise RuntimeError("release fixture contains a private locator")

        fixture_fingerprints.extend(
            [
                str(opportunity_total),
                str(document_total),
                str(company_total),
                str(interview_total),
                str(confirmed_evidence_total),
                str(rejected_evidence_total),
                str(company_conflict_total),
                str(stale_company_evidence_total),
                str(communication_draft_total),
                str(interview_conflict_total),
                str(preparation_budget_total),
                str(len(stored_platform_states)),
                str(available_platform_total),
                safety_scan.deterministic_fingerprint,
                business_summary.deterministic_fingerprint,
            ]
        )
        fingerprint = self._digest("|".join(fixture_fingerprints))
        return CandidateReleaseFixtureManifest(
            schema=FIXTURE_SCHEMA,
            career_schema_version=CAREER_SCHEMA_VERSION,
            opportunity_count=opportunity_total,
            document_count=document_total,
            company_count=company_total,
            interview_count=interview_total,
            confirmed_candidate_evidence_count=confirmed_evidence_total,
            rejected_candidate_evidence_count=rejected_evidence_total,
            company_conflict_count=company_conflict_total,
            stale_company_evidence_count=stale_company_evidence_total,
            communication_draft_count=communication_draft_total,
            interview_conflict_count=interview_conflict_total,
            preparation_budget_count=preparation_budget_total,
            platform_capability_state_count=len(stored_platform_states),
            available_platform_count=available_platform_total,
            external_writes_enabled=safety_scan.external_writes_enabled,
            contains_private_paths=safety_scan.contains_private_paths,
            safety_scan_fingerprint=safety_scan.deterministic_fingerprint,
            business_summary_fingerprint=(
                business_summary.deterministic_fingerprint
            ),
            deterministic_fingerprint=fingerprint,
        )
