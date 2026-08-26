from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from typing import Any, TYPE_CHECKING
from uuid import uuid4

from .company_research_v2_models import (
    BindingStatus,
    Company360Snapshot,
    CompanyEntity,
    CompanyResearchConflict,
    CompanyResearchDimensionState,
    CompanyResearchEvidenceV2,
    CompanyResearchRun,
    ConflictSeverity,
    ConflictStatus,
    DEFAULT_DIMENSION_REFRESH_DAYS,
    DimensionState,
    EntityVerificationStatus,
    EvidenceClaimType,
    EvidenceVerificationStatus,
    INDEPENDENT_SOURCE_CATEGORIES,
    OpportunityEntityBinding,
    RESEARCH_DIMENSION_LABELS,
    RESEARCH_DIMENSION_WEIGHTS,
    RESEARCH_TOPIC_DIMENSIONS,
    ResearchDimension,
    ResearchRunStatus,
    SourceCategory,
    semantic_fingerprint,
    utc_now_iso,
)

if TYPE_CHECKING:
    from .career_store import CareerRepository


def _json_dump(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_object(value: str) -> dict[str, Any]:
    payload = json.loads(value)
    if not isinstance(payload, dict):
        raise RuntimeError("company research payload must be a JSON object")
    return payload


class CompanyResearchV2VersionConflictError(ValueError):
    def __init__(self, domain: str, expected_version: int, current_version: int) -> None:
        self.domain = domain
        self.expected_version = expected_version
        self.current_version = current_version
        super().__init__(
            f"{domain} version conflict: expected={expected_version}, current={current_version}"
        )


class CompanyResearchV2FingerprintConflictError(ValueError):
    def __init__(self, domain: str, expected_fingerprint: str, current_fingerprint: str) -> None:
        self.domain = domain
        self.expected_fingerprint = expected_fingerprint
        self.current_fingerprint = current_fingerprint
        super().__init__(f"{domain} fingerprint conflict")


class CompanyResearchV2PolicyError(ValueError):
    pass


class CompanyResearchV2Repository:
    """Typed v14 store; it performs no network access or external writes."""

    def __init__(self, career_repository: CareerRepository) -> None:
        self.career_repository = career_repository

    @staticmethod
    def _assert_cas(
        *,
        domain: str,
        row: sqlite3.Row | None,
        expected_version: int,
        expected_fingerprint: str | None,
    ) -> int:
        current_version = int(row["version"]) if row is not None else 0
        if expected_version != current_version:
            raise CompanyResearchV2VersionConflictError(
                domain, expected_version, current_version
            )
        current_fingerprint = str(row["fingerprint"]) if row is not None else ""
        if (
            expected_fingerprint is not None
            and expected_fingerprint != current_fingerprint
        ):
            raise CompanyResearchV2FingerprintConflictError(
                domain, expected_fingerprint, current_fingerprint
            )
        return current_version + 1

    @staticmethod
    def _audit(
        connection: sqlite3.Connection,
        *,
        event_type: str,
        target_id: str,
        entity_id: str = "",
        opportunity_id: str = "",
        actor: str = "",
        payload: dict[str, Any] | None = None,
        created_at: str | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO company_research_v2_audit_events(
                audit_id, entity_id, opportunity_id, event_type,
                target_id, payload_json, actor, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"company_research_audit_{uuid4().hex}",
                entity_id,
                opportunity_id,
                event_type,
                target_id,
                _json_dump(payload or {}),
                actor,
                created_at or utc_now_iso(),
            ),
        )

    @staticmethod
    def _entity_from_row(row: sqlite3.Row) -> CompanyEntity:
        return CompanyEntity.from_dict(
            {
                **_json_object(str(row["payload_json"])),
                "entity_id": str(row["entity_id"]),
                "version": int(row["version"]),
                "actor": str(row["actor"]),
                "source": str(row["source"]),
                "created_at": str(row["created_at"]),
            }
        )

    @classmethod
    def _verified_identity_refs_are_valid(
        cls,
        connection: sqlite3.Connection,
        *,
        entity: CompanyEntity,
        evidence_ids: list[str],
        opportunity_id: str = "",
        require_opportunity_match: bool = False,
    ) -> bool:
        normalized_ids = list(
            dict.fromkeys(item.strip() for item in evidence_ids if item.strip())
        )
        if not normalized_ids:
            return False
        placeholders = ",".join("?" for _ in normalized_ids)
        rows = connection.execute(
            f"""
            SELECT * FROM company_research_evidence_v2
            WHERE evidence_id IN ({placeholders})
            """,
            normalized_ids,
        ).fetchall()
        if len(rows) != len(normalized_ids):
            return False
        items = [cls._evidence_from_row(row) for row in rows]
        if any(
            item.entity_id != entity.entity_id
            or item.dimension != ResearchDimension.IDENTITY.value
            or item.verification_status
            != EvidenceVerificationStatus.VERIFIED.value
            or item.source_category
            in {
                SourceCategory.EMPLOYEE_REVIEW_INTERVIEW.value,
                SourceCategory.UNCLASSIFIED.value,
            }
            for item in items
        ):
            return False
        if not cls._supplementary_evidence_has_primary_support(items):
            return False
        if require_opportunity_match and not any(
            item.opportunity_id == opportunity_id for item in items
        ):
            return False
        return True

    def save_entity(
        self,
        entity: CompanyEntity,
        *,
        expected_version: int,
        expected_fingerprint: str | None = None,
    ) -> CompanyEntity:
        entity.validate()
        fingerprint = entity.fingerprint()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if entity.verification_status == EntityVerificationStatus.VERIFIED.value:
                if not self._verified_identity_refs_are_valid(
                    connection,
                    entity=entity,
                    evidence_ids=entity.verification_evidence_ids,
                ):
                    raise CompanyResearchV2PolicyError(
                        "verified company identity requires current verified v2 identity evidence"
                    )
            current = connection.execute(
                """
                SELECT version, fingerprint, payload_json, entity_id,
                       actor, source, created_at
                FROM company_entities
                WHERE entity_id = ? AND is_current = 1
                """,
                (entity.entity_id,),
            ).fetchone()
            next_version = self._assert_cas(
                domain=f"company_entity:{entity.entity_id}",
                row=current,
                expected_version=expected_version,
                expected_fingerprint=expected_fingerprint,
            )
            if current is not None and str(current["fingerprint"]) == fingerprint:
                return self._entity_from_row(current)
            stable_key = entity.stable_identity_key
            if stable_key:
                candidate_rows = connection.execute(
                    """
                    SELECT * FROM company_entities
                    WHERE is_current = 1 AND entity_id <> ?
                    """,
                    (entity.entity_id,),
                ).fetchall()
                for candidate_row in candidate_rows:
                    candidate = self._entity_from_row(candidate_row)
                    duplicate_uscc = bool(
                        entity.unified_social_credit_code
                        and candidate.unified_social_credit_code
                        == entity.unified_social_credit_code
                    )
                    duplicate_domain = bool(
                        set(entity.official_domains) & set(candidate.official_domains)
                    )
                    if duplicate_uscc or duplicate_domain:
                        raise CompanyResearchV2PolicyError(
                            "stable company identity is already assigned to another entity"
                        )
            timestamp = utc_now_iso()
            connection.execute(
                "UPDATE company_entities SET is_current = 0 WHERE entity_id = ? AND is_current = 1",
                (entity.entity_id,),
            )
            stored = replace(entity, version=next_version, created_at=timestamp)
            payload = stored.to_storage_dict()
            connection.execute(
                """
                INSERT INTO company_entities(
                    entity_id, version, is_current, legal_name, aliases_json,
                    official_domains_json, unified_social_credit_code,
                    registered_address_json, identity_confidence,
                    verification_status, stable_identity_key, payload_json,
                    fingerprint, actor, source, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stored.entity_id,
                    stored.version,
                    stored.legal_name,
                    _json_dump(stored.aliases),
                    _json_dump(stored.official_domains),
                    stored.unified_social_credit_code,
                    _json_dump(stored.registered_address.to_dict()),
                    stored.identity_confidence,
                    stored.verification_status,
                    stored.stable_identity_key,
                    _json_dump(payload),
                    stored.fingerprint(),
                    stored.actor,
                    stored.source,
                    stored.created_at,
                ),
            )
            self._audit(
                connection,
                event_type="company_entity_saved",
                target_id=stored.entity_id,
                entity_id=stored.entity_id,
                actor=stored.actor,
                payload={
                    "version": stored.version,
                    "verificationStatus": stored.verification_status,
                    "stable": bool(stored.stable_identity_key),
                },
                created_at=timestamp,
            )
        return stored

    def get_entity(
        self,
        entity_id: str,
        *,
        version: int | None = None,
    ) -> CompanyEntity | None:
        with self.career_repository._connection() as connection:
            if version is None:
                row = connection.execute(
                    "SELECT * FROM company_entities WHERE entity_id = ? AND is_current = 1",
                    (entity_id,),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM company_entities WHERE entity_id = ? AND version = ?",
                    (entity_id, version),
                ).fetchone()
        return self._entity_from_row(row) if row is not None else None

    def list_entities(self, *, current_only: bool = True) -> list[CompanyEntity]:
        where = "WHERE is_current = 1" if current_only else ""
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                f"SELECT * FROM company_entities {where} ORDER BY legal_name, entity_id, version"
            ).fetchall()
        return [self._entity_from_row(row) for row in rows]

    @staticmethod
    def _binding_from_row(row: sqlite3.Row) -> OpportunityEntityBinding:
        return OpportunityEntityBinding.from_dict(
            {
                **_json_object(str(row["payload_json"])),
                "opportunity_id": str(row["opportunity_id"]),
                "version": int(row["version"]),
                "actor": str(row["actor"]),
                "source": str(row["source"]),
                "created_at": str(row["created_at"]),
            }
        )

    def bind_opportunity(
        self,
        binding: OpportunityEntityBinding,
        *,
        expected_version: int,
        expected_fingerprint: str | None = None,
    ) -> OpportunityEntityBinding:
        binding.validate()
        fingerprint = binding.fingerprint()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            opportunity = connection.execute(
                "SELECT 1 FROM job_opportunities WHERE opportunity_id = ?",
                (binding.opportunity_id,),
            ).fetchone()
            if opportunity is None:
                raise KeyError("opportunity does not exist")
            entity_row = connection.execute(
                "SELECT * FROM company_entities WHERE entity_id = ? AND version = ?",
                (binding.entity_id, binding.entity_version),
            ).fetchone()
            if entity_row is None:
                raise KeyError("company entity version does not exist")
            entity = self._entity_from_row(entity_row)
            if binding.binding_status == BindingStatus.VERIFIED.value and (
                not bool(entity_row["is_current"]) or not entity.is_stable_and_verified
            ):
                raise CompanyResearchV2PolicyError(
                    "verified opportunity binding requires a current stable verified entity"
                )
            if binding.binding_status == BindingStatus.VERIFIED.value:
                if not self._verified_identity_refs_are_valid(
                    connection,
                    entity=entity,
                    evidence_ids=entity.verification_evidence_ids,
                ):
                    raise CompanyResearchV2PolicyError(
                        "verified opportunity binding requires valid entity identity evidence"
                    )
                if not self._verified_identity_refs_are_valid(
                    connection,
                    entity=entity,
                    evidence_ids=binding.evidence_ids,
                    opportunity_id=binding.opportunity_id,
                    require_opportunity_match=True,
                ):
                    raise CompanyResearchV2PolicyError(
                        "verified opportunity binding requires current verified v2 identity evidence for that opportunity"
                    )
            current = connection.execute(
                """
                SELECT * FROM opportunity_company_entity_bindings
                WHERE opportunity_id = ? AND is_current = 1
                """,
                (binding.opportunity_id,),
            ).fetchone()
            next_version = self._assert_cas(
                domain=f"opportunity_entity_binding:{binding.opportunity_id}",
                row=current,
                expected_version=expected_version,
                expected_fingerprint=expected_fingerprint,
            )
            if current is not None and str(current["fingerprint"]) == fingerprint:
                return self._binding_from_row(current)
            timestamp = utc_now_iso()
            stored = replace(binding, version=next_version, created_at=timestamp)
            connection.execute(
                """
                UPDATE opportunity_company_entity_bindings SET is_current = 0
                WHERE opportunity_id = ? AND is_current = 1
                """,
                (binding.opportunity_id,),
            )
            connection.execute(
                """
                INSERT INTO opportunity_company_entity_bindings(
                    opportunity_id, version, is_current, entity_id,
                    entity_version, binding_status, confidence,
                    evidence_ids_json, payload_json, fingerprint,
                    actor, source, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stored.opportunity_id,
                    stored.version,
                    stored.entity_id,
                    stored.entity_version,
                    stored.binding_status,
                    stored.confidence,
                    _json_dump(stored.evidence_ids),
                    _json_dump(stored.to_storage_dict()),
                    stored.fingerprint(),
                    stored.actor,
                    stored.source,
                    stored.created_at,
                ),
            )
            self._audit(
                connection,
                event_type="opportunity_entity_binding_saved",
                target_id=stored.opportunity_id,
                entity_id=stored.entity_id,
                opportunity_id=stored.opportunity_id,
                actor=stored.actor,
                payload={
                    "version": stored.version,
                    "bindingStatus": stored.binding_status,
                    "entityVersion": stored.entity_version,
                },
                created_at=timestamp,
            )
        return stored

    def get_opportunity_binding(
        self,
        opportunity_id: str,
    ) -> OpportunityEntityBinding | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM opportunity_company_entity_bindings
                WHERE opportunity_id = ? AND is_current = 1
                """,
                (opportunity_id,),
            ).fetchone()
        return self._binding_from_row(row) if row is not None else None

    def shared_entity_for_opportunity(self, opportunity_id: str) -> CompanyEntity | None:
        """The only cross-opportunity sharing gate: binding and entity must both pass."""

        with self.career_repository._connection() as connection:
            binding_row = connection.execute(
                """
                SELECT * FROM opportunity_company_entity_bindings
                WHERE opportunity_id = ?
                  AND is_current = 1
                  AND binding_status = 'verified'
                """,
                (opportunity_id,),
            ).fetchone()
            if binding_row is None:
                return None
            binding = self._binding_from_row(binding_row)
            entity_row = connection.execute(
                """
                SELECT * FROM company_entities
                WHERE entity_id = ? AND version = ? AND is_current = 1
                  AND verification_status = 'verified'
                  AND stable_identity_key <> ''
                """,
                (binding.entity_id, binding.entity_version),
            ).fetchone()
            if entity_row is None:
                return None
            entity = self._entity_from_row(entity_row)
            if not self._verified_identity_refs_are_valid(
                connection,
                entity=entity,
                evidence_ids=entity.verification_evidence_ids,
            ):
                return None
            if not self._verified_identity_refs_are_valid(
                connection,
                entity=entity,
                evidence_ids=binding.evidence_ids,
                opportunity_id=opportunity_id,
                require_opportunity_match=True,
            ):
                return None
            return entity

    @staticmethod
    def _run_from_row(row: sqlite3.Row) -> CompanyResearchRun:
        return CompanyResearchRun.from_dict(
            {
                **_json_object(str(row["payload_json"])),
                "run_id": str(row["run_id"]),
                "version": int(row["version"]),
                "created_at": str(row["created_at"]),
            }
        )

    def create_research_run(self, run: CompanyResearchRun) -> CompanyResearchRun:
        return self.save_research_run(run, expected_version=0)

    def save_research_run(
        self,
        run: CompanyResearchRun,
        *,
        expected_version: int,
        expected_fingerprint: str | None = None,
    ) -> CompanyResearchRun:
        run.validate()
        fingerprint = run.fingerprint()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute(
                "SELECT 1 FROM company_entities WHERE entity_id = ? AND is_current = 1",
                (run.entity_id,),
            ).fetchone() is None:
                raise KeyError("company entity does not exist")
            current = connection.execute(
                "SELECT * FROM company_research_runs_v2 WHERE run_id = ? AND is_current = 1",
                (run.run_id,),
            ).fetchone()
            next_version = self._assert_cas(
                domain=f"company_research_run:{run.run_id}",
                row=current,
                expected_version=expected_version,
                expected_fingerprint=expected_fingerprint,
            )
            if current is not None:
                previous = self._run_from_row(current)
                allowed = {
                    ResearchRunStatus.PLANNED.value: {
                        ResearchRunStatus.PLANNED.value,
                        ResearchRunStatus.RUNNING.value,
                        ResearchRunStatus.CANCELLED.value,
                    },
                    ResearchRunStatus.RUNNING.value: {
                        ResearchRunStatus.RUNNING.value,
                        ResearchRunStatus.COMPLETED.value,
                        ResearchRunStatus.FAILED.value,
                        ResearchRunStatus.CANCELLED.value,
                    },
                    ResearchRunStatus.COMPLETED.value: {ResearchRunStatus.COMPLETED.value},
                    ResearchRunStatus.FAILED.value: {ResearchRunStatus.FAILED.value},
                    ResearchRunStatus.CANCELLED.value: {ResearchRunStatus.CANCELLED.value},
                }
                if run.status not in allowed[previous.status]:
                    raise CompanyResearchV2PolicyError("invalid research run state transition")
                if str(current["fingerprint"]) == fingerprint:
                    return previous
            elif run.status != ResearchRunStatus.PLANNED.value:
                raise CompanyResearchV2PolicyError("new research run must start as planned")
            timestamp = utc_now_iso()
            stored = replace(run, version=next_version, created_at=timestamp)
            connection.execute(
                "UPDATE company_research_runs_v2 SET is_current = 0 WHERE run_id = ? AND is_current = 1",
                (run.run_id,),
            )
            connection.execute(
                """
                INSERT INTO company_research_runs_v2(
                    run_id, version, is_current, entity_id, opportunity_id,
                    status, source_matrix_json, requested_dimensions_json,
                    payload_json, fingerprint, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stored.run_id,
                    stored.version,
                    stored.entity_id,
                    stored.opportunity_id,
                    stored.status,
                    _json_dump(stored.source_matrix),
                    _json_dump(stored.requested_dimensions),
                    _json_dump(stored.to_storage_dict()),
                    stored.fingerprint(),
                    stored.created_at,
                ),
            )
            self._audit(
                connection,
                event_type="company_research_run_saved",
                target_id=stored.run_id,
                entity_id=stored.entity_id,
                opportunity_id=stored.opportunity_id,
                payload={"version": stored.version, "status": stored.status},
                created_at=timestamp,
            )
        return stored

    def update_research_run_status(
        self,
        run_id: str,
        *,
        status: str,
        expected_version: int,
        expected_fingerprint: str | None = None,
        error_code: str = "",
        error_message: str = "",
    ) -> CompanyResearchRun:
        current = self.get_research_run(run_id)
        if current is None:
            raise KeyError("research run does not exist")
        timestamp = utc_now_iso()
        updated = replace(
            current,
            status=status,
            started_at=(timestamp if status == ResearchRunStatus.RUNNING.value and not current.started_at else current.started_at),
            finished_at=(
                timestamp
                if status
                in {
                    ResearchRunStatus.COMPLETED.value,
                    ResearchRunStatus.FAILED.value,
                    ResearchRunStatus.CANCELLED.value,
                }
                else ""
            ),
            error_code=error_code,
            error_message=error_message,
        )
        return self.save_research_run(
            updated,
            expected_version=expected_version,
            expected_fingerprint=expected_fingerprint,
        )

    def get_research_run(self, run_id: str) -> CompanyResearchRun | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM company_research_runs_v2 WHERE run_id = ? AND is_current = 1",
                (run_id,),
            ).fetchone()
        return self._run_from_row(row) if row is not None else None

    def list_research_runs(self, entity_id: str) -> list[CompanyResearchRun]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM company_research_runs_v2
                WHERE entity_id = ? AND is_current = 1
                ORDER BY created_at DESC, run_id
                """,
                (entity_id,),
            ).fetchall()
        return [self._run_from_row(row) for row in rows]

    @staticmethod
    def _evidence_from_row(row: sqlite3.Row) -> CompanyResearchEvidenceV2:
        payload = _json_object(str(row["payload_json"]))
        payload.update(
            {
                "evidence_id": str(row["evidence_id"]),
                "entity_id": str(row["entity_id"]),
                "opportunity_id": str(row["opportunity_id"]),
                "dimension": str(row["dimension"]),
                "research_topic": str(row["research_topic"]),
                "source_category": str(row["source_category"]),
                "source_kind": str(row["source_kind"]),
                "provider_id": str(row["provider_id"]),
                "supplementary_only": bool(row["supplementary_only"]),
                "source_url": str(row["source_url"]),
                "source_title": str(row["source_title"]),
                "published_at": str(row["published_at"]),
                "captured_at": str(row["captured_at"]),
                "source_tier": str(row["source_tier"]),
                "confidence": int(row["confidence"]),
                "claim_type": str(row["claim_type"]),
                "stance": str(row["stance"]),
                "relation": str(row["relation"]),
                "source_family": str(row["source_family"]),
                "content_hash": str(row["content_hash"]),
                "verification_status": str(row["verification_status"]),
                "criticality": str(row["criticality"]),
                "anonymous": bool(row["anonymous"]),
                "supersedes_evidence_id": str(row["supersedes_evidence_id"]),
                "conclusion_id": str(row["conclusion_id"]),
                "contradiction_group_id": str(row["contradiction_group_id"]),
                "origin_kind": str(row["origin_kind"]),
                "legacy_category": str(row["legacy_category"]),
                "migration_note": str(row["migration_note"]),
                "created_at": str(row["created_at"]),
            }
        )
        return CompanyResearchEvidenceV2.from_dict(payload)

    def save_evidence(
        self,
        evidence: CompanyResearchEvidenceV2,
    ) -> CompanyResearchEvidenceV2:
        evidence.validate()
        if evidence.verification_status == EvidenceVerificationStatus.VERIFIED.value:
            raise CompanyResearchV2PolicyError(
                "new evidence must be saved pending and verified through verify_evidence_set"
            )
        if not evidence.entity_id and evidence.origin_kind != "legacy_migration":
            raise CompanyResearchV2PolicyError(
                "new v2 evidence must bind to an explicit provisional or verified entity"
            )
        fingerprint = evidence.fingerprint()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM company_research_evidence_v2 WHERE evidence_id = ?",
                (evidence.evidence_id,),
            ).fetchone()
            if existing is not None:
                if str(existing["fingerprint"]) == fingerprint:
                    return self._evidence_from_row(existing)
                raise CompanyResearchV2FingerprintConflictError(
                    f"company_research_evidence:{evidence.evidence_id}",
                    fingerprint,
                    str(existing["fingerprint"]),
                )
            if evidence.entity_id and connection.execute(
                "SELECT 1 FROM company_entities WHERE entity_id = ? AND is_current = 1",
                (evidence.entity_id,),
            ).fetchone() is None:
                raise KeyError("company entity does not exist")
            if evidence.supersedes_evidence_id:
                prior = connection.execute(
                    "SELECT * FROM company_research_evidence_v2 WHERE evidence_id = ?",
                    (evidence.supersedes_evidence_id,),
                ).fetchone()
                if prior is None or str(prior["entity_id"]) != evidence.entity_id:
                    raise CompanyResearchV2PolicyError(
                        "superseded evidence must exist under the same entity"
                    )
            payload = evidence.to_storage_dict()
            connection.execute(
                """
                INSERT INTO company_research_evidence_v2(
                    evidence_id, entity_id, opportunity_id, dimension,
                    research_topic, source_category, source_kind, provider_id,
                    supplementary_only, source_url, source_title, published_at,
                    captured_at, source_tier, confidence, claim_type, stance,
                    relation, source_family, content_hash, verification_status,
                    criticality, anonymous, supersedes_evidence_id,
                    conclusion_id, contradiction_group_id, origin_kind,
                    legacy_evidence_id, legacy_category, migration_note,
                    payload_json, fingerprint, created_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?
                )
                """,
                (
                    evidence.evidence_id,
                    evidence.entity_id,
                    evidence.opportunity_id,
                    evidence.dimension,
                    evidence.research_topic,
                    evidence.source_category,
                    evidence.source_kind,
                    evidence.provider_id,
                    int(evidence.supplementary_only),
                    evidence.source_url,
                    evidence.source_title,
                    evidence.published_at,
                    evidence.captured_at,
                    evidence.source_tier,
                    evidence.confidence,
                    evidence.claim_type,
                    evidence.stance,
                    evidence.relation,
                    evidence.source_family,
                    evidence.content_hash,
                    evidence.verification_status,
                    evidence.criticality,
                    int(evidence.anonymous),
                    evidence.supersedes_evidence_id,
                    evidence.conclusion_id,
                    evidence.contradiction_group_id,
                    evidence.origin_kind,
                    evidence.legacy_category,
                    evidence.migration_note,
                    _json_dump(payload),
                    fingerprint,
                    evidence.created_at,
                ),
            )
            if evidence.supersedes_evidence_id:
                self._set_evidence_status(
                    connection,
                    evidence.supersedes_evidence_id,
                    status=EvidenceVerificationStatus.SUPERSEDED.value,
                    claim_type=None,
                )
            self._audit(
                connection,
                event_type="company_research_evidence_saved",
                target_id=evidence.evidence_id,
                entity_id=evidence.entity_id,
                opportunity_id=evidence.opportunity_id,
                payload={
                    "verificationStatus": evidence.verification_status,
                    "claimType": evidence.claim_type,
                    "sourceCategory": evidence.source_category,
                    "sourceKind": evidence.source_kind,
                    "providerId": evidence.provider_id,
                    "supplementaryOnly": evidence.supplementary_only,
                    "sourceFamily": evidence.source_family,
                },
                created_at=evidence.created_at,
            )
        return evidence

    @classmethod
    def _set_evidence_status(
        cls,
        connection: sqlite3.Connection,
        evidence_id: str,
        *,
        status: str,
        claim_type: str | None,
    ) -> CompanyResearchEvidenceV2:
        row = connection.execute(
            "SELECT * FROM company_research_evidence_v2 WHERE evidence_id = ?",
            (evidence_id,),
        ).fetchone()
        if row is None:
            raise KeyError("evidence does not exist")
        current = cls._evidence_from_row(row)
        updated = replace(
            current,
            verification_status=status,
            claim_type=claim_type or current.claim_type,
        )
        updated.validate()
        connection.execute(
            """
            UPDATE company_research_evidence_v2
            SET verification_status = ?, claim_type = ?,
                payload_json = ?, fingerprint = ?
            WHERE evidence_id = ?
            """,
            (
                updated.verification_status,
                updated.claim_type,
                _json_dump(updated.to_storage_dict()),
                updated.fingerprint(),
                evidence_id,
            ),
        )
        return updated

    def get_evidence(self, evidence_id: str) -> CompanyResearchEvidenceV2 | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM company_research_evidence_v2 WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
        return self._evidence_from_row(row) if row is not None else None

    def list_evidence(
        self,
        *,
        entity_id: str | None = None,
        opportunity_id: str | None = None,
        dimension: str | None = None,
        research_topic: str | None = None,
        include_superseded: bool = False,
    ) -> list[CompanyResearchEvidenceV2]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if entity_id is not None:
            clauses.append("entity_id = ?")
            parameters.append(entity_id)
        if opportunity_id is not None:
            clauses.append("opportunity_id = ?")
            parameters.append(opportunity_id)
        if dimension is not None:
            clauses.append("dimension = ?")
            parameters.append(dimension)
        if research_topic is not None:
            clauses.append("research_topic = ?")
            parameters.append(research_topic)
        if not include_superseded:
            clauses.append("verification_status <> 'superseded'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM company_research_evidence_v2
                {where}
                ORDER BY captured_at DESC, evidence_id
                """,
                parameters,
            ).fetchall()
        return [self._evidence_from_row(row) for row in rows]

    @staticmethod
    def _independent_source_count(
        evidence_items: list[CompanyResearchEvidenceV2],
    ) -> int:
        """Cluster mirrors when either declared family or exact content matches."""

        parents = list(range(len(evidence_items)))

        def find(index: int) -> int:
            while parents[index] != index:
                parents[index] = parents[parents[index]]
                index = parents[index]
            return index

        def union(left: int, right: int) -> None:
            left_root = find(left)
            right_root = find(right)
            if left_root != right_root:
                parents[right_root] = left_root

        for left, first in enumerate(evidence_items):
            for right in range(left + 1, len(evidence_items)):
                second = evidence_items[right]
                same_family = (
                    first.source_family.casefold() == second.source_family.casefold()
                )
                same_content = bool(
                    first.content_hash
                    and second.content_hash
                    and first.content_hash == second.content_hash
                )
                if same_family or same_content:
                    union(left, right)
        return len({find(index) for index in range(len(evidence_items))})

    @classmethod
    def _supplementary_evidence_has_primary_support(
        cls,
        evidence_items: list[CompanyResearchEvidenceV2],
    ) -> bool:
        """Ensure every supplementary fact is carried by independent primary proof."""

        for item in evidence_items:
            if not item.supplementary_only:
                continue
            if not item.conclusion_id or item.relation != "supporting":
                return False
            primary_support = [
                candidate
                for candidate in evidence_items
                if not candidate.supplementary_only
                and candidate.dimension == item.dimension
                and candidate.conclusion_id == item.conclusion_id
                and candidate.relation == "supporting"
            ]
            if not primary_support or cls._independent_source_count(
                [item, *primary_support]
            ) < 2:
                return False
        return True

    def verify_evidence_set(
        self,
        evidence_ids: list[str],
        *,
        actor: str,
        expected_fingerprints: dict[str, str] | None = None,
    ) -> list[CompanyResearchEvidenceV2]:
        normalized_ids = list(dict.fromkeys(item.strip() for item in evidence_ids if item.strip()))
        if not normalized_ids:
            raise ValueError("evidence_ids must not be empty")
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" for _ in normalized_ids)
            rows = connection.execute(
                f"SELECT * FROM company_research_evidence_v2 WHERE evidence_id IN ({placeholders})",
                normalized_ids,
            ).fetchall()
            if len(rows) != len(normalized_ids):
                raise KeyError("one or more evidence records do not exist")
            evidence_items = [self._evidence_from_row(row) for row in rows]
            entity_ids = {item.entity_id for item in evidence_items}
            if len(entity_ids) != 1 or not next(iter(entity_ids)):
                raise CompanyResearchV2PolicyError(
                    "a verification set must belong to one explicit company entity"
                )
            entity_id = next(iter(entity_ids))
            entity_row = connection.execute(
                "SELECT * FROM company_entities WHERE entity_id = ? AND is_current = 1",
                (entity_id,),
            ).fetchone()
            if entity_row is None:
                raise CompanyResearchV2PolicyError(
                    "evidence verification requires a current company entity"
                )
            entity = self._entity_from_row(entity_row)
            provisional_identity_bootstrap = not entity.is_stable_and_verified
            if provisional_identity_bootstrap and any(
                item.dimension != ResearchDimension.IDENTITY.value
                or item.source_category
                not in {
                    SourceCategory.OFFICIAL_REGULATORY.value,
                    SourceCategory.COMPANY_FIRST_PARTY.value,
                }
                or item.source_tier != "primary"
                or item.confidence < 80
                for item in evidence_items
            ):
                raise CompanyResearchV2PolicyError(
                    "a provisional entity can verify only high-confidence primary identity evidence"
                )
            for row, item in zip(rows, evidence_items):
                if expected_fingerprints is not None:
                    expected = expected_fingerprints.get(item.evidence_id)
                    if expected is None or expected != str(row["fingerprint"]):
                        raise CompanyResearchV2FingerprintConflictError(
                            f"company_research_evidence:{item.evidence_id}",
                            expected or "",
                            str(row["fingerprint"]),
                        )
                if item.verification_status not in {
                    EvidenceVerificationStatus.PENDING.value,
                    EvidenceVerificationStatus.CONFLICT.value,
                    EvidenceVerificationStatus.VERIFIED.value,
                }:
                    raise CompanyResearchV2PolicyError(
                        "rejected, stale or superseded evidence cannot be verified"
                    )
                if item.origin_kind == "search_summary":
                    raise CompanyResearchV2PolicyError(
                        "search summaries remain reported claims; verify source documents instead"
                    )
                if item.claim_type == EvidenceClaimType.MODEL_INFERENCE.value:
                    raise CompanyResearchV2PolicyError(
                        "model inferences cannot be promoted to verified facts"
                    )
                if item.source_category in {
                    SourceCategory.EMPLOYEE_REVIEW_INTERVIEW.value,
                    SourceCategory.UNCLASSIFIED.value,
                }:
                    raise CompanyResearchV2PolicyError(
                        "employee/anonymous or unclassified evidence cannot be marked verified"
                    )
                if item.confidence < 70:
                    raise CompanyResearchV2PolicyError(
                        "verified evidence requires confidence >= 70"
                    )
                if item.is_key_negative and not item.content_hash:
                    raise CompanyResearchV2PolicyError(
                        "key risk/negative verification requires a captured content hash"
                    )
            key_negative_groups: dict[
                tuple[str, str], list[CompanyResearchEvidenceV2]
            ] = {}
            for item in evidence_items:
                if item.is_key_negative:
                    if not item.conclusion_id:
                        raise CompanyResearchV2PolicyError(
                            "key negative evidence requires a conclusion_id"
                        )
                    key_negative_groups.setdefault(
                        (item.dimension, item.conclusion_id), []
                    ).append(item)
            for group in key_negative_groups.values():
                supporting = [
                    item for item in group if item.relation == "supporting"
                ]
                categories = {item.source_category for item in supporting}
                if (
                    len(categories) < 2
                    or self._independent_source_count(supporting) < 2
                ):
                    raise CompanyResearchV2PolicyError(
                        "key risk/negative verification requires two independent source categories and families"
                    )
            for item in evidence_items:
                if not item.supplementary_only:
                    continue
                if not item.conclusion_id or item.relation != "supporting":
                    raise CompanyResearchV2PolicyError(
                        "supplementary evidence requires a supported conclusion_id"
                    )
                primary_support = [
                    candidate
                    for candidate in evidence_items
                    if not candidate.supplementary_only
                    and candidate.dimension == item.dimension
                    and candidate.conclusion_id == item.conclusion_id
                    and candidate.relation == "supporting"
                ]
                if not primary_support or self._independent_source_count(
                    [item, *primary_support]
                ) < 2:
                    raise CompanyResearchV2PolicyError(
                        "supplementary evidence cannot be the sole fact source"
                    )
            updated: list[CompanyResearchEvidenceV2] = []
            for item in evidence_items:
                verified = self._set_evidence_status(
                    connection,
                    item.evidence_id,
                    status=EvidenceVerificationStatus.VERIFIED.value,
                    claim_type=EvidenceClaimType.VERIFIED_FACT.value,
                )
                updated.append(verified)
                self._audit(
                    connection,
                    event_type="company_research_evidence_verified",
                    target_id=item.evidence_id,
                    entity_id=item.entity_id,
                    opportunity_id=item.opportunity_id,
                    actor=actor.strip(),
                    payload={
                        "sourceCategory": item.source_category,
                        "sourceKind": item.source_kind,
                        "providerId": item.provider_id,
                        "supplementaryOnly": item.supplementary_only,
                        "sourceFamily": item.source_family,
                        "conclusionId": item.conclusion_id,
                    },
                )
        by_id = {item.evidence_id: item for item in updated}
        return [by_id[evidence_id] for evidence_id in normalized_ids]

    @staticmethod
    def _conflict_from_row(row: sqlite3.Row) -> CompanyResearchConflict:
        return CompanyResearchConflict.from_dict(
            {
                **_json_object(str(row["payload_json"])),
                "conflict_id": str(row["conflict_id"]),
                "version": int(row["version"]),
                "actor": str(row["actor"]),
                "created_at": str(row["created_at"]),
            }
        )

    def save_conflict(
        self,
        conflict: CompanyResearchConflict,
        *,
        expected_version: int,
        expected_fingerprint: str | None = None,
    ) -> CompanyResearchConflict:
        conflict.validate()
        fingerprint = conflict.fingerprint()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" for _ in conflict.evidence_ids)
            evidence_rows = connection.execute(
                f"""
                SELECT evidence_id, entity_id, dimension
                FROM company_research_evidence_v2
                WHERE evidence_id IN ({placeholders})
                """,
                conflict.evidence_ids,
            ).fetchall()
            if len(evidence_rows) != len(conflict.evidence_ids) or any(
                str(row["entity_id"]) != conflict.entity_id
                or str(row["dimension"]) != conflict.dimension
                for row in evidence_rows
            ):
                raise CompanyResearchV2PolicyError(
                    "conflict evidence must exist under the same entity and dimension"
                )
            current = connection.execute(
                """
                SELECT * FROM company_research_conflicts_v2
                WHERE conflict_id = ? AND is_current = 1
                """,
                (conflict.conflict_id,),
            ).fetchone()
            next_version = self._assert_cas(
                domain=f"company_research_conflict:{conflict.conflict_id}",
                row=current,
                expected_version=expected_version,
                expected_fingerprint=expected_fingerprint,
            )
            if current is not None and str(current["fingerprint"]) == fingerprint:
                return self._conflict_from_row(current)
            timestamp = utc_now_iso()
            stored = replace(conflict, version=next_version, created_at=timestamp)
            connection.execute(
                "UPDATE company_research_conflicts_v2 SET is_current = 0 WHERE conflict_id = ? AND is_current = 1",
                (conflict.conflict_id,),
            )
            connection.execute(
                """
                INSERT INTO company_research_conflicts_v2(
                    conflict_id, version, is_current, entity_id, dimension,
                    severity, status, evidence_ids_json, payload_json,
                    fingerprint, actor, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stored.conflict_id,
                    stored.version,
                    stored.entity_id,
                    stored.dimension,
                    stored.severity,
                    stored.status,
                    _json_dump(stored.evidence_ids),
                    _json_dump(stored.semantic_dict()),
                    stored.fingerprint(),
                    stored.actor,
                    stored.created_at,
                ),
            )
            self._audit(
                connection,
                event_type="company_research_conflict_saved",
                target_id=stored.conflict_id,
                entity_id=stored.entity_id,
                actor=stored.actor,
                payload={
                    "version": stored.version,
                    "severity": stored.severity,
                    "status": stored.status,
                },
                created_at=timestamp,
            )
        return stored

    def resolve_conflict(
        self,
        conflict_id: str,
        *,
        resolution_note: str,
        selected_evidence_ids: list[str],
        actor: str,
        expected_version: int,
        expected_fingerprint: str | None = None,
    ) -> CompanyResearchConflict:
        current = self.get_conflict(conflict_id)
        if current is None:
            raise KeyError("conflict does not exist")
        return self.save_conflict(
            replace(
                current,
                status=ConflictStatus.RESOLVED.value,
                resolution_note=resolution_note,
                selected_evidence_ids=selected_evidence_ids,
                actor=actor,
            ),
            expected_version=expected_version,
            expected_fingerprint=expected_fingerprint,
        )

    def get_conflict(self, conflict_id: str) -> CompanyResearchConflict | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM company_research_conflicts_v2
                WHERE conflict_id = ? AND is_current = 1
                """,
                (conflict_id,),
            ).fetchone()
        return self._conflict_from_row(row) if row is not None else None

    def list_conflicts(
        self,
        entity_id: str,
        *,
        open_only: bool = False,
    ) -> list[CompanyResearchConflict]:
        status_clause = "AND status = 'open'" if open_only else ""
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM company_research_conflicts_v2
                WHERE entity_id = ? AND is_current = 1 {status_clause}
                ORDER BY created_at DESC, conflict_id
                """,
                (entity_id,),
            ).fetchall()
        return [self._conflict_from_row(row) for row in rows]

    @staticmethod
    def _dimension_from_row(row: sqlite3.Row) -> CompanyResearchDimensionState:
        return CompanyResearchDimensionState.from_dict(
            {
                **_json_object(str(row["payload_json"])),
                "entity_id": str(row["entity_id"]),
                "dimension": str(row["dimension"]),
                "version": int(row["version"]),
                "actor": str(row["actor"]),
                "created_at": str(row["created_at"]),
            }
        )

    def save_dimension_state(
        self,
        dimension_state: CompanyResearchDimensionState,
        *,
        expected_version: int,
        expected_fingerprint: str | None = None,
    ) -> CompanyResearchDimensionState:
        dimension_state.validate()
        timestamp = utc_now_iso()
        if dimension_state.state in {
            DimensionState.VERIFIED.value,
            DimensionState.REPORTED.value,
        }:
            last_refreshed_at = dimension_state.last_refreshed_at or timestamp
            if dimension_state.next_refresh_at:
                next_refresh_at = dimension_state.next_refresh_at
            else:
                parsed = datetime.fromisoformat(last_refreshed_at.replace("Z", "+00:00"))
                next_refresh_at = (
                    parsed + timedelta(days=dimension_state.refresh_interval_days)
                ).isoformat()
            dimension_state = replace(
                dimension_state,
                last_refreshed_at=last_refreshed_at,
                next_refresh_at=next_refresh_at,
            )
            dimension_state.validate()
        fingerprint = dimension_state.fingerprint()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            entity_row = connection.execute(
                "SELECT * FROM company_entities WHERE entity_id = ? AND is_current = 1",
                (dimension_state.entity_id,),
            ).fetchone()
            if entity_row is None:
                raise KeyError("company entity does not exist")
            evidence_rows: list[sqlite3.Row] = []
            if dimension_state.evidence_ids:
                placeholders = ",".join("?" for _ in dimension_state.evidence_ids)
                evidence_rows = connection.execute(
                    f"SELECT * FROM company_research_evidence_v2 WHERE evidence_id IN ({placeholders})",
                    dimension_state.evidence_ids,
                ).fetchall()
                if len(evidence_rows) != len(dimension_state.evidence_ids) or any(
                    str(row["entity_id"]) != dimension_state.entity_id
                    or str(row["dimension"]) != dimension_state.dimension
                    for row in evidence_rows
                ):
                    raise CompanyResearchV2PolicyError(
                        "dimension evidence must exist under the same entity and dimension"
                    )
            if dimension_state.state == DimensionState.VERIFIED.value:
                if dimension_state.dimension == ResearchDimension.IDENTITY.value:
                    if not self._entity_from_row(entity_row).is_stable_and_verified:
                        raise CompanyResearchV2PolicyError(
                            "verified identity dimension requires a stable verified entity"
                        )
                    if not any(
                        str(row["verification_status"])
                        == EvidenceVerificationStatus.VERIFIED.value
                        for row in evidence_rows
                    ):
                        raise CompanyResearchV2PolicyError(
                            "explicit verified identity state requires verified v2 identity evidence"
                        )
                else:
                    verified_items = [
                        self._evidence_from_row(row)
                        for row in evidence_rows
                        if str(row["verification_status"])
                        == EvidenceVerificationStatus.VERIFIED.value
                    ]
                    if not verified_items:
                        raise CompanyResearchV2PolicyError(
                            "verified dimension requires verified v2 evidence"
                        )
                    if not self._supplementary_evidence_has_primary_support(
                        verified_items
                    ):
                        raise CompanyResearchV2PolicyError(
                            "supplementary evidence cannot be the sole fact source"
                        )
                    if dimension_state.dimension == ResearchDimension.LEGAL_REGULATORY_RISK.value:
                        categories = {item.source_category for item in verified_items}
                        if (
                            len(categories) < 2
                            or self._independent_source_count(verified_items) < 2
                        ):
                            raise CompanyResearchV2PolicyError(
                                "verified legal/regulatory risk dimension requires two independent source categories and families"
                            )
            if dimension_state.state == DimensionState.REPORTED.value and not any(
                str(row["verification_status"])
                in {
                    EvidenceVerificationStatus.PENDING.value,
                    EvidenceVerificationStatus.VERIFIED.value,
                    EvidenceVerificationStatus.CONFLICT.value,
                }
                for row in evidence_rows
            ):
                raise CompanyResearchV2PolicyError(
                    "reported dimension requires active pending, verified or conflicting evidence"
                )
            if dimension_state.state == DimensionState.CONFLICT.value:
                placeholders = ",".join("?" for _ in dimension_state.unresolved_conflict_ids)
                conflicts = connection.execute(
                    f"""
                    SELECT conflict_id, entity_id, dimension, status
                    FROM company_research_conflicts_v2
                    WHERE conflict_id IN ({placeholders}) AND is_current = 1
                    """,
                    dimension_state.unresolved_conflict_ids,
                ).fetchall()
                if len(conflicts) != len(dimension_state.unresolved_conflict_ids) or any(
                    str(row["entity_id"]) != dimension_state.entity_id
                    or str(row["dimension"]) != dimension_state.dimension
                    or str(row["status"]) != ConflictStatus.OPEN.value
                    for row in conflicts
                ):
                    raise CompanyResearchV2PolicyError(
                        "conflict dimension state requires matching open conflicts"
                    )
            current = connection.execute(
                """
                SELECT * FROM company_research_dimension_states_v2
                WHERE entity_id = ? AND dimension = ? AND is_current = 1
                """,
                (dimension_state.entity_id, dimension_state.dimension),
            ).fetchone()
            next_version = self._assert_cas(
                domain=(
                    f"company_research_dimension:{dimension_state.entity_id}:"
                    f"{dimension_state.dimension}"
                ),
                row=current,
                expected_version=expected_version,
                expected_fingerprint=expected_fingerprint,
            )
            if current is not None and str(current["fingerprint"]) == fingerprint:
                return self._dimension_from_row(current)
            stored = replace(
                dimension_state,
                version=next_version,
                created_at=timestamp,
            )
            connection.execute(
                """
                UPDATE company_research_dimension_states_v2 SET is_current = 0
                WHERE entity_id = ? AND dimension = ? AND is_current = 1
                """,
                (stored.entity_id, stored.dimension),
            )
            connection.execute(
                """
                INSERT INTO company_research_dimension_states_v2(
                    entity_id, dimension, version, is_current, state,
                    refresh_interval_days, last_refreshed_at, next_refresh_at,
                    evidence_ids_json, unresolved_conflict_ids_json,
                    payload_json, fingerprint, actor, created_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stored.entity_id,
                    stored.dimension,
                    stored.version,
                    stored.state,
                    stored.refresh_interval_days,
                    stored.last_refreshed_at,
                    stored.next_refresh_at,
                    _json_dump(stored.evidence_ids),
                    _json_dump(stored.unresolved_conflict_ids),
                    _json_dump(stored.semantic_dict()),
                    stored.fingerprint(),
                    stored.actor,
                    stored.created_at,
                ),
            )
            self._audit(
                connection,
                event_type="company_research_dimension_saved",
                target_id=stored.dimension,
                entity_id=stored.entity_id,
                actor=stored.actor,
                payload={
                    "version": stored.version,
                    "state": stored.state,
                    "refreshIntervalDays": stored.refresh_interval_days,
                },
                created_at=timestamp,
            )
        return stored

    def get_dimension_state(
        self,
        entity_id: str,
        dimension: str,
    ) -> CompanyResearchDimensionState | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM company_research_dimension_states_v2
                WHERE entity_id = ? AND dimension = ? AND is_current = 1
                """,
                (entity_id, dimension),
            ).fetchone()
        return self._dimension_from_row(row) if row is not None else None

    def list_dimension_states(
        self,
        entity_id: str,
    ) -> list[CompanyResearchDimensionState]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM company_research_dimension_states_v2
                WHERE entity_id = ? AND is_current = 1
                ORDER BY dimension
                """,
                (entity_id,),
            ).fetchall()
        return [self._dimension_from_row(row) for row in rows]

    @staticmethod
    def _snapshot_from_row(row: sqlite3.Row) -> Company360Snapshot:
        return Company360Snapshot.from_dict(
            {
                "snapshot_id": str(row["snapshot_id"]),
                "entity_id": str(row["entity_id"]),
                "input_fingerprint": str(row["input_fingerprint"]),
                "completion_percent": float(row["completion_percent"]),
                "readiness_status": str(row["readiness_status"]),
                "payload": _json_object(str(row["payload_json"])),
                "version": int(row["version"]),
                "created_at": str(row["created_at"]),
            }
        )

    @staticmethod
    def _timestamp_is_due(value: str, now: datetime) -> bool:
        if not value:
            return False
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed <= now

    def build_company_360_snapshot(
        self,
        entity_id: str,
        *,
        persist: bool = True,
    ) -> Company360Snapshot:
        """Build one transactionally consistent, current-evidence-only snapshot."""

        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE" if persist else "BEGIN DEFERRED")
            entity_row = connection.execute(
                "SELECT * FROM company_entities WHERE entity_id = ? AND is_current = 1",
                (entity_id,),
            ).fetchone()
            if entity_row is None:
                raise KeyError("company entity does not exist")
            entity = self._entity_from_row(entity_row)
            dimension_rows = connection.execute(
                """
                SELECT * FROM company_research_dimension_states_v2
                WHERE entity_id = ? AND is_current = 1
                ORDER BY dimension
                """,
                (entity_id,),
            ).fetchall()
            evidence_rows = connection.execute(
                """
                SELECT * FROM company_research_evidence_v2
                WHERE entity_id = ? AND verification_status <> 'superseded'
                ORDER BY captured_at DESC, evidence_id
                """,
                (entity_id,),
            ).fetchall()
            conflict_rows = connection.execute(
                """
                SELECT * FROM company_research_conflicts_v2
                WHERE entity_id = ? AND is_current = 1
                ORDER BY created_at DESC, conflict_id
                """,
                (entity_id,),
            ).fetchall()
            binding_rows = connection.execute(
                """
                SELECT * FROM opportunity_company_entity_bindings
                WHERE entity_id = ? AND is_current = 1
                ORDER BY opportunity_id
                """,
                (entity_id,),
            ).fetchall()
            run_rows = connection.execute(
                """
                SELECT * FROM company_research_runs_v2
                WHERE entity_id = ? AND is_current = 1
                ORDER BY created_at DESC, run_id
                """,
                (entity_id,),
            ).fetchall()

            stored_states = {
                str(row["dimension"]): self._dimension_from_row(row)
                for row in dimension_rows
            }
            evidence = [self._evidence_from_row(row) for row in evidence_rows]
            evidence_by_id = {item.evidence_id: item for item in evidence}
            conflicts = [self._conflict_from_row(row) for row in conflict_rows]
            open_conflicts_by_id = {
                item.conflict_id: item
                for item in conflicts
                if item.status == ConflictStatus.OPEN.value
            }
            identity_evidence_valid = self._verified_identity_refs_are_valid(
                connection,
                entity=entity,
                evidence_ids=entity.verification_evidence_ids,
            )
            now = datetime.now(timezone.utc)
            effective_states: dict[str, dict[str, Any]] = {}
            for dimension, weight in RESEARCH_DIMENSION_WEIGHTS.items():
                stored = stored_states.get(dimension)
                state = stored.state if stored else DimensionState.UNKNOWN.value
                if dimension == ResearchDimension.IDENTITY.value:
                    state = (
                        DimensionState.VERIFIED.value
                        if entity.is_stable_and_verified and identity_evidence_valid
                        else (
                            DimensionState.CONFLICT.value
                            if entity.verification_status
                            == EntityVerificationStatus.CONFLICT.value
                            else DimensionState.UNKNOWN.value
                        )
                    )
                elif stored:
                    referenced_items = [
                        evidence_by_id[evidence_id]
                        for evidence_id in stored.evidence_ids
                        if evidence_id in evidence_by_id
                    ]
                    all_references_active = (
                        len(referenced_items) == len(stored.evidence_ids)
                        and bool(referenced_items)
                    )
                    if state == DimensionState.VERIFIED.value:
                        verified_items = [
                            item
                            for item in referenced_items
                            if item.verification_status
                            == EvidenceVerificationStatus.VERIFIED.value
                        ]
                        verification_is_current = (
                            all_references_active
                            and bool(verified_items)
                            and self._supplementary_evidence_has_primary_support(
                                verified_items
                            )
                        )
                        if dimension == ResearchDimension.LEGAL_REGULATORY_RISK.value:
                            verification_is_current = (
                                verification_is_current
                                and len(
                                    {item.source_category for item in verified_items}
                                )
                                >= 2
                                and self._independent_source_count(verified_items) >= 2
                            )
                        if not verification_is_current:
                            state = DimensionState.STALE.value
                    elif state == DimensionState.REPORTED.value and not (
                        all_references_active
                        and any(
                            item.verification_status
                            in {
                                EvidenceVerificationStatus.PENDING.value,
                                EvidenceVerificationStatus.VERIFIED.value,
                                EvidenceVerificationStatus.CONFLICT.value,
                            }
                            for item in referenced_items
                        )
                    ):
                        state = DimensionState.STALE.value
                    elif state == DimensionState.CONFLICT.value and not all(
                        conflict_id in open_conflicts_by_id
                        for conflict_id in stored.unresolved_conflict_ids
                    ):
                        state = (
                            DimensionState.REPORTED.value
                            if all_references_active
                            else DimensionState.UNKNOWN.value
                        )
                    if state in {
                        DimensionState.VERIFIED.value,
                        DimensionState.REPORTED.value,
                    } and self._timestamp_is_due(stored.next_refresh_at, now):
                        state = DimensionState.STALE.value
                effective_states[dimension] = {
                    "dimension": dimension,
                    "label": RESEARCH_DIMENSION_LABELS[dimension],
                    "weight": weight,
                    "state": state,
                    "refreshIntervalDays": (
                        stored.refresh_interval_days
                        if stored
                        else DEFAULT_DIMENSION_REFRESH_DAYS[dimension]
                    ),
                    "lastRefreshedAt": stored.last_refreshed_at if stored else "",
                    "nextRefreshAt": stored.next_refresh_at if stored else "",
                    "evidenceIds": list(stored.evidence_ids) if stored else [],
                    "unresolvedConflictIds": (
                        list(stored.unresolved_conflict_ids) if stored else []
                    ),
                    "note": stored.note if stored else "",
                }

            if entity.is_stable_and_verified and identity_evidence_valid:
                completion = sum(
                    item["weight"]
                    * (
                        1.0
                        if item["state"] == DimensionState.VERIFIED.value
                        else 0.5
                        if item["state"] == DimensionState.REPORTED.value
                        else 0.0
                    )
                    for item in effective_states.values()
                )
            else:
                completion = 0.0
            completion = round(float(completion), 1)
            unresolved_major = [
                conflict
                for conflict in conflicts
                if conflict.status == ConflictStatus.OPEN.value
                and conflict.severity
                in {ConflictSeverity.MAJOR.value, ConflictSeverity.CRITICAL.value}
            ]
            risk_verified = (
                effective_states[ResearchDimension.LEGAL_REGULATORY_RISK.value]["state"]
                == DimensionState.VERIFIED.value
            )
            identity_verified = (
                effective_states[ResearchDimension.IDENTITY.value]["state"]
                == DimensionState.VERIFIED.value
            )
            ready = (
                completion >= 80
                and identity_verified
                and risk_verified
                and not unresolved_major
            )
            gaps: list[dict[str, str]] = []
            next_actions: list[str] = []
            if not identity_verified:
                gaps.append({"code": "identity_unverified", "message": "公司主体尚未稳定核验"})
                next_actions.append("核验法定全称及统一社会信用代码或官网域名")
            if not risk_verified:
                gaps.append({"code": "risk_unverified", "message": "法律/监管风险维度尚未核实"})
                next_actions.append("补充至少两个独立来源类别的法律/监管风险证据")
            if unresolved_major:
                gaps.append(
                    {
                        "code": "major_conflict_open",
                        "message": f"仍有 {len(unresolved_major)} 个重大或关键冲突未处理",
                    }
                )
                next_actions.append("处理重大证据冲突并保留解决依据")
            for dimension, item in effective_states.items():
                if item["state"] != DimensionState.VERIFIED.value:
                    gaps.append(
                        {
                            "code": f"dimension_{item['state']}",
                            "message": f"{item['label']}：{item['state']}",
                        }
                    )
                    if item["state"] == DimensionState.STALE.value:
                        next_actions.append(f"刷新{item['label']}证据")
                    elif item["state"] == DimensionState.CONFLICT.value:
                        next_actions.append(f"解决{item['label']}证据冲突")
                    elif item["state"] in {
                        DimensionState.UNKNOWN.value,
                        DimensionState.REPORTED.value,
                    }:
                        next_actions.append(f"补齐并交叉核验{item['label']}证据")

            source_coverage: dict[str, dict[str, int]] = {}
            for category in sorted(INDEPENDENT_SOURCE_CATEGORIES):
                category_items = [item for item in evidence if item.source_category == category]
                source_coverage[category] = {
                    "records": len(category_items),
                    "sourceFamilies": self._independent_source_count(category_items),
                    "verifiedRecords": sum(
                        item.verification_status == EvidenceVerificationStatus.VERIFIED.value
                        for item in category_items
                    ),
                }
            bindings = [self._binding_from_row(row) for row in binding_rows]
            verified_opportunity_ids = [
                item.opportunity_id
                for item in bindings
                if identity_evidence_valid
                and item.binding_status == BindingStatus.VERIFIED.value
                and item.entity_version == entity.version
                and self._verified_identity_refs_are_valid(
                    connection,
                    entity=entity,
                    evidence_ids=item.evidence_ids,
                    opportunity_id=item.opportunity_id,
                    require_opportunity_match=True,
                )
            ]
            runs = [self._run_from_row(row) for row in run_rows]
            payload = {
                "company": entity.to_public_dict(),
                "summary": {
                    "researchBasicComplete": ready,
                    "whyStillResearching": [gap["message"] for gap in gaps] if not ready else [],
                },
                "dimensions": [effective_states[key] for key in RESEARCH_DIMENSION_WEIGHTS],
                "evidence": [
                    {
                        "evidenceId": item.evidence_id,
                        "dimension": item.dimension,
                        "researchTopic": item.research_topic,
                        "summary": item.summary,
                        "sourceUrl": item.source_url,
                        "sourceTitle": item.source_title,
                        "publishedAt": item.published_at,
                        "capturedAt": item.captured_at,
                        "sourceCategory": item.source_category,
                        "sourceKind": item.source_kind,
                        "providerId": item.provider_id,
                        "supplementaryOnly": item.supplementary_only,
                        "sourceTier": item.source_tier,
                        "sourceFamily": item.source_family,
                        "confidence": item.confidence,
                        "claimType": item.claim_type,
                        "stance": item.stance,
                        "relation": item.relation,
                        "verificationStatus": item.verification_status,
                        "criticality": item.criticality,
                        "supersedesEvidenceId": item.supersedes_evidence_id,
                        "conclusionId": item.conclusion_id,
                        "contradictionGroupId": item.contradiction_group_id,
                    }
                    for item in evidence
                ],
                "sourceCoverage": source_coverage,
                "conflicts": [
                    {
                        "conflictId": item.conflict_id,
                        "dimension": item.dimension,
                        "severity": item.severity,
                        "status": item.status,
                        "evidenceIds": list(item.evidence_ids),
                        "resolutionNote": item.resolution_note,
                    }
                    for item in conflicts
                ],
                "opportunityBindings": [item.to_public_dict() for item in bindings],
                "verifiedOpportunityIds": verified_opportunity_ids,
                "researchRuns": [
                    {
                        "runId": item.run_id,
                        "status": item.status,
                        "opportunityId": item.opportunity_id,
                        "sourceMatrix": list(item.source_matrix),
                        "requestedDimensions": list(item.requested_dimensions),
                        "startedAt": item.started_at,
                        "finishedAt": item.finished_at,
                    }
                    for item in runs
                ],
                "gaps": gaps,
                "nextActions": list(dict.fromkeys(next_actions)),
                "readinessPolicy": {
                    "minimumCompletionPercent": 80,
                    "identityMustBeVerified": True,
                    "legalRegulatoryRiskMustBeVerified": True,
                    "openMajorOrCriticalConflictAllowed": False,
                    "dimensionWeights": dict(RESEARCH_DIMENSION_WEIGHTS),
                    "verifiedCredit": 1.0,
                    "reportedCredit": 0.5,
                    "otherStateCredit": 0.0,
                },
            }
            input_fingerprint = semantic_fingerprint(
                {
                    "entity": str(entity_row["fingerprint"]),
                    "dimensions": [str(row["fingerprint"]) for row in dimension_rows],
                    "evidence": [str(row["fingerprint"]) for row in evidence_rows],
                    "conflicts": [str(row["fingerprint"]) for row in conflict_rows],
                    "bindings": [str(row["fingerprint"]) for row in binding_rows],
                    "runs": [str(row["fingerprint"]) for row in run_rows],
                    "effectiveDimensionStates": {
                        dimension: item["state"]
                        for dimension, item in effective_states.items()
                    },
                    "identityEvidenceValid": identity_evidence_valid,
                    "verifiedOpportunityIds": verified_opportunity_ids,
                }
            )
            current = connection.execute(
                "SELECT * FROM company_360_snapshots_v2 WHERE entity_id = ? AND is_current = 1",
                (entity_id,),
            ).fetchone()
            if current is not None and str(current["input_fingerprint"]) == input_fingerprint:
                return self._snapshot_from_row(current)
            snapshot = Company360Snapshot(
                snapshot_id=f"company_360:{entity_id}",
                entity_id=entity_id,
                input_fingerprint=input_fingerprint,
                completion_percent=completion,
                readiness_status="ready" if ready else "researching",
                payload=payload,
                version=(int(current["version"]) + 1 if current is not None else 1),
                created_at=utc_now_iso(),
            )
            snapshot.validate()
            if persist:
                connection.execute(
                    "UPDATE company_360_snapshots_v2 SET is_current = 0 WHERE entity_id = ? AND is_current = 1",
                    (entity_id,),
                )
                connection.execute(
                    """
                    INSERT INTO company_360_snapshots_v2(
                        snapshot_id, version, is_current, entity_id,
                        input_fingerprint, completion_percent,
                        readiness_status, payload_json, created_at
                    ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot.snapshot_id,
                        snapshot.version,
                        snapshot.entity_id,
                        snapshot.input_fingerprint,
                        snapshot.completion_percent,
                        snapshot.readiness_status,
                        _json_dump(snapshot.payload),
                        snapshot.created_at,
                    ),
                )
                self._audit(
                    connection,
                    event_type="company_360_snapshot_built",
                    target_id=snapshot.snapshot_id,
                    entity_id=entity_id,
                    payload={
                        "version": snapshot.version,
                        "completionPercent": snapshot.completion_percent,
                        "readinessStatus": snapshot.readiness_status,
                    },
                    created_at=snapshot.created_at,
                )
        return snapshot

    def get_company_360_snapshot(self, entity_id: str) -> Company360Snapshot | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM company_360_snapshots_v2 WHERE entity_id = ? AND is_current = 1",
                (entity_id,),
            ).fetchone()
        return self._snapshot_from_row(row) if row is not None else None

    def list_audit_events(
        self,
        entity_id: str,
        *,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        normalized_limit = min(max(int(limit), 1), 1_000)
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM company_research_v2_audit_events
                WHERE entity_id = ?
                ORDER BY created_at DESC, audit_id DESC
                LIMIT ?
                """,
                (entity_id, normalized_limit),
            ).fetchall()
        return [
            {
                "auditId": str(row["audit_id"]),
                "entityId": str(row["entity_id"]),
                "opportunityId": str(row["opportunity_id"]),
                "eventType": str(row["event_type"]),
                "targetId": str(row["target_id"]),
                "payload": _json_object(str(row["payload_json"])),
                "actor": str(row["actor"]),
                "createdAt": str(row["created_at"]),
            }
            for row in rows
        ]

    def health_report(self) -> dict[str, Any]:
        tables = (
            "company_entities",
            "opportunity_company_entity_bindings",
            "company_research_runs_v2",
            "company_research_evidence_v2",
            "company_research_conflicts_v2",
            "company_research_dimension_states_v2",
            "company_360_snapshots_v2",
            "company_research_v2_audit_events",
        )
        with self.career_repository._connection() as connection:
            counts = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in tables
            }
            invariants = {
                "legacyPendingUnbound": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM company_research_evidence_v2
                        WHERE origin_kind = 'legacy_migration'
                          AND entity_id = ''
                          AND verification_status = 'pending'
                        """
                    ).fetchone()[0]
                ),
                "legacyUnsafe": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM company_research_evidence_v2
                        WHERE origin_kind = 'legacy_migration'
                          AND (entity_id <> '' OR verification_status <> 'pending')
                        """
                    ).fetchone()[0]
                ),
                "verifiedEmployeeEvidence": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM company_research_evidence_v2
                        WHERE source_category = 'employee_review_interview'
                          AND verification_status = 'verified'
                        """
                    ).fetchone()[0]
                ),
                "invalidVerifiedBindings": int(
                    connection.execute(
                        """
                        SELECT COUNT(*)
                        FROM opportunity_company_entity_bindings AS binding
                        LEFT JOIN company_entities AS entity
                          ON entity.entity_id = binding.entity_id
                         AND entity.version = binding.entity_version
                        WHERE binding.is_current = 1
                          AND binding.binding_status = 'verified'
                          AND (
                              entity.entity_id IS NULL
                              OR entity.is_current <> 1
                              OR entity.verification_status <> 'verified'
                              OR entity.stable_identity_key = ''
                          )
                        """
                    ).fetchone()[0]
                ),
                "openMajorConflicts": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM company_research_conflicts_v2
                        WHERE is_current = 1 AND status = 'open'
                          AND severity IN ('major', 'critical')
                        """
                    ).fetchone()[0]
                ),
                "staleDimensions": int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM company_research_dimension_states_v2
                        WHERE is_current = 1
                          AND state IN ('verified', 'reported')
                          AND next_refresh_at <> ''
                          AND next_refresh_at <= ?
                        """,
                        (utc_now_iso(),),
                    ).fetchone()[0]
                ),
            }
            topic_rows = connection.execute(
                """
                SELECT dimension, research_topic, origin_kind
                FROM company_research_evidence_v2
                """
            ).fetchall()
            invariants["invalidResearchTopics"] = sum(
                (
                    str(row["research_topic"]) == "unknown"
                    and str(row["origin_kind"]) != "legacy_migration"
                )
                or (
                    str(row["research_topic"]) != "unknown"
                    and RESEARCH_TOPIC_DIMENSIONS.get(str(row["research_topic"]))
                    != str(row["dimension"])
                )
                for row in topic_rows
            )
            verified_entity_rows = connection.execute(
                """
                SELECT * FROM company_entities
                WHERE is_current = 1 AND verification_status = 'verified'
                """
            ).fetchall()
            entities_by_version: dict[tuple[str, int], CompanyEntity] = {}
            invalid_entity_evidence = 0
            for row in verified_entity_rows:
                entity = self._entity_from_row(row)
                entities_by_version[(entity.entity_id, entity.version)] = entity
                if not self._verified_identity_refs_are_valid(
                    connection,
                    entity=entity,
                    evidence_ids=entity.verification_evidence_ids,
                ):
                    invalid_entity_evidence += 1
            invariants["invalidVerifiedEntityEvidence"] = invalid_entity_evidence

            verified_binding_rows = connection.execute(
                """
                SELECT * FROM opportunity_company_entity_bindings
                WHERE is_current = 1 AND binding_status = 'verified'
                """
            ).fetchall()
            invalid_bindings = 0
            for row in verified_binding_rows:
                binding = self._binding_from_row(row)
                entity = entities_by_version.get(
                    (binding.entity_id, binding.entity_version)
                )
                if entity is None:
                    entity_row = connection.execute(
                        """
                        SELECT * FROM company_entities
                        WHERE entity_id = ? AND version = ? AND is_current = 1
                        """,
                        (binding.entity_id, binding.entity_version),
                    ).fetchone()
                    entity = (
                        self._entity_from_row(entity_row)
                        if entity_row is not None
                        else None
                    )
                if (
                    entity is None
                    or not entity.is_stable_and_verified
                    or not self._verified_identity_refs_are_valid(
                        connection,
                        entity=entity,
                        evidence_ids=entity.verification_evidence_ids,
                    )
                    or not self._verified_identity_refs_are_valid(
                        connection,
                        entity=entity,
                        evidence_ids=binding.evidence_ids,
                        opportunity_id=binding.opportunity_id,
                        require_opportunity_match=True,
                    )
                ):
                    invalid_bindings += 1
            invariants["invalidVerifiedBindings"] = invalid_bindings

            noncanonical_sources = 0
            source_rows = connection.execute(
                """
                SELECT * FROM company_research_evidence_v2
                WHERE origin_kind <> 'legacy_migration'
                """
            ).fetchall()
            for row in source_rows:
                try:
                    item = self._evidence_from_row(row)
                except ValueError:
                    noncanonical_sources += 1
                    continue
                if (
                    item.source_url != str(row["source_url"])
                    or item.source_family != str(row["source_family"])
                    or item.supplementary_only
                    != bool(row["supplementary_only"])
                ):
                    noncanonical_sources += 1
            invariants["nonCanonicalEvidenceSources"] = noncanonical_sources
        return {
            "schemaVersion": 14,
            "tableCounts": counts,
            "invariants": invariants,
            "healthy": (
                invariants["legacyUnsafe"] == 0
                and invariants["verifiedEmployeeEvidence"] == 0
                and invariants["invalidVerifiedEntityEvidence"] == 0
                and invariants["invalidVerifiedBindings"] == 0
                and invariants["invalidResearchTopics"] == 0
                and invariants["nonCanonicalEvidenceSources"] == 0
            ),
        }
