from __future__ import annotations

from dataclasses import asdict, replace
from hashlib import sha256
import json
import re
import sqlite3
from typing import Any, Protocol
from uuid import uuid4

from .candidate_contribution_hypothesis_models import (
    CONTRIBUTION_HYPOTHESIS_USE_SCOPES,
    ContributionHypothesis,
    ContributionHypothesisEvent,
    HypothesisLearningTask,
    semantic_fingerprint,
    utc_now_iso,
)
from .candidate_contribution_hypothesis_schema import (
    apply_candidate_contribution_hypothesis_schema,
)
from .career_models import CandidateEvidenceStatus, JobOpportunity, JobRequirement
from .career_store import CareerRepository
from .interview_evidence_positioning import InterviewEvidencePositioningService


class ContributionHypothesisReasoner(Protocol):
    """Optional structured reasoner; implementations may only propose drafts."""

    def generate_contribution_hypothesis(
        self,
        context: dict[str, Any],
    ) -> dict[str, Any]: ...


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _status_value(value: object) -> str:
    return str(getattr(value, "value", value)).strip()


def _bounded_strings(
    value: object,
    label: str,
    *,
    maximum_items: int = 30,
    maximum_length: int = 1000,
) -> list[str]:
    if not isinstance(value, list) or len(value) > maximum_items:
        raise ValueError(f"{label}必须是数量不超过{maximum_items}的字符串列表")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{label}必须是字符串列表")
        normalized = item.strip()
        if not normalized:
            continue
        if len(normalized) > maximum_length or "\x00" in normalized:
            raise ValueError(f"{label}包含过长或无效内容")
        if normalized not in result:
            result.append(normalized)
    return result


def _hypothesis_state_fingerprint(hypothesis: ContributionHypothesis) -> str:
    payload = asdict(hypothesis)
    for key in ("created_at", "updated_at"):
        payload.pop(key, None)
    return semantic_fingerprint(payload)


_SAFE_TRIGGER_REFERENCE_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$"
)
_STORED_TRIGGER_REFERENCE_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$"
)
_PRIVATE_LOCATOR_PATTERN = re.compile(
    r"(?i)(?:[a-z]:[\\/]|\\\\[^\\\s]+[\\/]|(?:file|local):/{0,2}|"
    r"/(?:home|users|private|tmp|var|etc)/|"
    r"(?:token|api[_-]?key|secret|password)\s*=\s*[^\s&]+)"
)
_EXTERNAL_FACT_SCOPES = frozenset({"resume", "recruiter_chat", "interview"})


def _contains_private_locator(value: object) -> bool:
    return bool(_PRIVATE_LOCATOR_PATTERN.search(str(value)))


def _trigger_reference_with_content(
    base_reference: str,
    trigger_text_hash: str,
) -> str:
    normalized = base_reference.strip()
    if not _SAFE_TRIGGER_REFERENCE_PATTERN.fullmatch(normalized):
        raise ValueError(
            "trigger_reference must be an opaque identifier without paths, URLs or raw text"
        )
    return f"{normalized}:content:{trigger_text_hash[:24]}"


def _job_trigger_text(opportunity: object, requirements: list[object]) -> str:
    return "\n".join(
        value
        for value in (
            str(getattr(opportunity, "job_title", "")),
            str(getattr(opportunity, "jd_text", "")),
            str(getattr(opportunity, "role_responsibilities", "")),
            *(str(getattr(item, "requirement_text", "")) for item in requirements),
        )
        if value.strip()
    )


def _source_snapshot_from_connection(
    career_repository: CareerRepository,
    connection: sqlite3.Connection,
    source_evidence_id: str,
    *,
    claim_ids: list[str] | None = None,
) -> tuple[object, list[object], str]:
    record_row = connection.execute(
        """
        SELECT payload_json FROM candidate_evidence_records
        WHERE evidence_id = ?
        """,
        (source_evidence_id.strip(),),
    ).fetchone()
    if record_row is None:
        raise ValueError("贡献假设来源证据不存在")
    record = career_repository._candidate_evidence_record_from_row(record_row)
    if _status_value(record.status) == CandidateEvidenceStatus.REJECTED.value:
        raise ValueError("已拒绝候选人证据不能生成贡献假设")
    claim_rows = connection.execute(
        """
        SELECT payload_json FROM candidate_claims
        WHERE evidence_id = ? ORDER BY claim_id
        """,
        (record.evidence_id,),
    ).fetchall()
    all_claims = [
        career_repository._candidate_claim_from_row(row) for row in claim_rows
    ]
    normalized_claim_ids = list(
        dict.fromkeys(str(value).strip() for value in (claim_ids or []) if str(value).strip())
    )
    selected_ids = set(
        normalized_claim_ids or [claim.claim_id for claim in all_claims]
    )
    claims = [
        claim
        for claim in all_claims
        if claim.claim_id in selected_ids
        and _status_value(claim.status) != CandidateEvidenceStatus.REJECTED.value
    ]
    if not claims or {claim.claim_id for claim in claims} != selected_ids:
        raise ValueError("贡献假设必须绑定真实且未拒绝的来源声明")
    payload = {
        "record": {
            "evidenceId": record.evidence_id,
            "profileId": record.profile_id,
            "evidenceType": record.evidence_type,
            "title": record.title,
            "objective": record.objective,
            "responsibilities": list(record.responsibilities),
            "technicalStack": list(record.technical_stack),
            "challenges": list(record.challenges),
            "actions": list(record.actions),
            "verifiableResults": list(record.verifiable_results),
            "retrospective": record.retrospective,
            "sourceReferenceHashes": sorted(
                sha256(value.strip().encode("utf-8")).hexdigest()
                for value in record.source_references
                if value.strip()
            ),
            "status": _status_value(record.status),
            "version": record.version,
            "supersedesEvidenceId": record.supersedes_evidence_id,
        },
        "claims": [
            {
                "claimId": claim.claim_id,
                "claimType": claim.claim_type,
                "statement": claim.statement,
                "canonicalName": claim.canonical_name,
                "skills": list(claim.skills),
                "tags": list(claim.tags),
                "metrics": list(claim.metrics),
                "sourceReferenceHash": (
                    sha256(claim.source_reference.strip().encode("utf-8")).hexdigest()
                    if claim.source_reference.strip()
                    else ""
                ),
                "useScopes": sorted(set(claim.use_scopes)),
                "status": _status_value(claim.status),
                "version": claim.version,
            }
            for claim in sorted(claims, key=lambda item: item.claim_id)
        ],
    }
    return record, claims, semantic_fingerprint(payload)


def _source_is_superseded_from_connection(
    career_repository: CareerRepository,
    connection: sqlite3.Connection,
    source_evidence_id: str,
    profile_id: str,
) -> bool:
    rows = connection.execute(
        """
        SELECT payload_json FROM candidate_evidence_records
        WHERE profile_id = ? AND status = 'user_confirmed'
        """,
        (profile_id.strip(),),
    ).fetchall()
    return source_evidence_id in {
        record.supersedes_evidence_id.strip()
        for record in (
            career_repository._candidate_evidence_record_from_row(row) for row in rows
        )
        if record.supersedes_evidence_id.strip()
    }


def _job_trigger_hash_from_connection(
    connection: sqlite3.Connection,
    opportunity_id: str,
) -> str:
    opportunity_row = connection.execute(
        "SELECT payload_json FROM job_opportunities WHERE opportunity_id = ?",
        (opportunity_id.strip(),),
    ).fetchone()
    if opportunity_row is None:
        raise ValueError("contribution hypothesis opportunity no longer exists")
    opportunity = JobOpportunity.from_dict(json.loads(opportunity_row["payload_json"]))
    requirement_rows = connection.execute(
        """
        SELECT * FROM job_requirements
        WHERE opportunity_id = ?
        ORDER BY category, canonical_name, requirement_id
        """,
        (opportunity_id.strip(),),
    ).fetchall()
    requirements = [JobRequirement(**dict(row)) for row in requirement_rows]
    trigger_text = _job_trigger_text(opportunity, requirements)
    if not trigger_text:
        raise ValueError("current opportunity has no JD trigger text")
    return sha256(trigger_text.encode("utf-8")).hexdigest()


def _job_requirement_ids_from_connection(
    connection: sqlite3.Connection,
    opportunity_id: str,
) -> set[str]:
    opportunity_exists = connection.execute(
        "SELECT 1 FROM job_opportunities WHERE opportunity_id = ?",
        (opportunity_id.strip(),),
    ).fetchone()
    if opportunity_exists is None:
        raise ValueError("contribution hypothesis opportunity no longer exists")
    return {
        str(row["requirement_id"])
        for row in connection.execute(
            "SELECT requirement_id FROM job_requirements WHERE opportunity_id = ?",
            (opportunity_id.strip(),),
        ).fetchall()
    }


class ContributionHypothesisRepository:
    """Transactional ledger for inferred, never-self-confirming contribution notes."""

    def __init__(self, career_repository: CareerRepository) -> None:
        self.career_repository = career_repository
        with self.career_repository._connection() as connection:
            apply_candidate_contribution_hypothesis_schema(connection)

    @staticmethod
    def _scopes(
        connection: sqlite3.Connection,
        hypothesis_id: str,
    ) -> list[str]:
        return [
            str(row["use_scope"])
            for row in connection.execute(
                """
                SELECT use_scope
                FROM candidate_contribution_hypothesis_scopes
                WHERE hypothesis_id = ?
                ORDER BY use_scope
                """,
                (hypothesis_id,),
            ).fetchall()
        ]

    @classmethod
    def _hypothesis_from_row(
        cls,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
    ) -> ContributionHypothesis:
        hypothesis = ContributionHypothesis(
            hypothesis_id=str(row["hypothesis_id"]),
            profile_id=str(row["profile_id"]),
            opportunity_id=str(row["opportunity_id"]),
            source_evidence_id=str(row["source_evidence_id"]),
            source_claim_ids=list(json.loads(row["source_claim_ids_json"])),
            source_fingerprint=str(row["source_fingerprint"]),
            trigger_kind=str(row["trigger_kind"]),
            trigger_reference=str(row["trigger_reference"]),
            trigger_text_hash=str(row["trigger_text_hash"]),
            title=str(row["title"]),
            hypothesis_text=str(row["hypothesis_text"]),
            inference_basis=list(json.loads(row["inference_basis_json"])),
            confidence=int(row["confidence"]),
            follow_up_points=list(json.loads(row["follow_up_points_json"])),
            review_topics=list(json.loads(row["review_topics_json"])),
            minimal_verification_tasks=list(
                json.loads(row["minimal_verification_tasks_json"])
            ),
            status=str(row["status"]),
            use_scopes=cls._scopes(connection, str(row["hypothesis_id"])),
            revision=int(row["revision"]),
            created_by=str(row["created_by"]),
            confirmed_by=str(row["confirmed_by"]),
            rejection_reason=str(row["rejection_reason"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            confirmed_at=str(row["confirmed_at"]),
            rejected_at=str(row["rejected_at"]),
        )
        hypothesis.validate()
        cls._verify_event_tail(connection, hypothesis)
        return hypothesis

    @staticmethod
    def _verify_event_tail(
        connection: sqlite3.Connection,
        hypothesis: ContributionHypothesis,
    ) -> None:
        row = connection.execute(
            """
            SELECT action, after_fingerprint
            FROM candidate_contribution_hypothesis_events
            WHERE hypothesis_id = ?
            ORDER BY rowid DESC LIMIT 1
            """,
            (hypothesis.hypothesis_id,),
        ).fetchone()
        if row is None:
            raise RuntimeError("contribution hypothesis has no append-only origin event")
        if str(row["after_fingerprint"]) != _hypothesis_state_fingerprint(hypothesis):
            raise RuntimeError(
                "contribution hypothesis state does not match its append-only event tail"
            )

    @staticmethod
    def _task_from_row(row: sqlite3.Row) -> HypothesisLearningTask:
        task = HypothesisLearningTask(
            task_id=str(row["task_id"]),
            hypothesis_id=str(row["hypothesis_id"]),
            task_kind=str(row["task_kind"]),
            content=str(row["content"]),
            source_fingerprint=str(row["source_fingerprint"]),
            status=str(row["status"]),
            revision=int(row["revision"]),
            completion_evidence=str(row["completion_evidence"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            completed_at=str(row["completed_at"]),
        )
        task.validate()
        return task

    @staticmethod
    def _insert_event(
        connection: sqlite3.Connection,
        event: ContributionHypothesisEvent,
    ) -> None:
        event.validate()
        connection.execute(
            """
            INSERT INTO candidate_contribution_hypothesis_events(
                event_id, hypothesis_id, action, actor, from_status, to_status,
                before_fingerprint, after_fingerprint, metadata_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.hypothesis_id,
                event.action,
                event.actor,
                event.from_status,
                event.to_status,
                event.before_fingerprint,
                event.after_fingerprint,
                _json(event.metadata),
                event.created_at,
            ),
        )

    @staticmethod
    def _insert_hypothesis(
        connection: sqlite3.Connection,
        hypothesis: ContributionHypothesis,
    ) -> sqlite3.Cursor:
        return connection.execute(
            """
            INSERT OR IGNORE INTO candidate_contribution_hypotheses(
                hypothesis_id, profile_id, opportunity_id, source_evidence_id,
                source_claim_ids_json, source_fingerprint, trigger_kind,
                trigger_reference, trigger_text_hash, title, hypothesis_text,
                inference_basis_json, confidence, follow_up_points_json,
                review_topics_json, minimal_verification_tasks_json, status,
                revision, created_by, confirmed_by, rejection_reason, created_at,
                updated_at, confirmed_at, rejected_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?
            )
            """,
            (
                hypothesis.hypothesis_id,
                hypothesis.profile_id,
                hypothesis.opportunity_id,
                hypothesis.source_evidence_id,
                _json(hypothesis.source_claim_ids),
                hypothesis.source_fingerprint,
                hypothesis.trigger_kind,
                hypothesis.trigger_reference,
                hypothesis.trigger_text_hash,
                hypothesis.title,
                hypothesis.hypothesis_text,
                _json(hypothesis.inference_basis),
                hypothesis.confidence,
                _json(hypothesis.follow_up_points),
                _json(hypothesis.review_topics),
                _json(hypothesis.minimal_verification_tasks),
                hypothesis.status,
                hypothesis.revision,
                hypothesis.created_by,
                hypothesis.confirmed_by,
                hypothesis.rejection_reason,
                hypothesis.created_at,
                hypothesis.updated_at,
                hypothesis.confirmed_at,
                hypothesis.rejected_at,
            ),
        )

    def create(self, hypothesis: ContributionHypothesis) -> tuple[ContributionHypothesis, bool]:
        hypothesis.validate()
        if (
            hypothesis.status != "draft"
            or hypothesis.revision != 1
            or hypothesis.use_scopes
            or hypothesis.confirmed_by
            or hypothesis.confirmed_at
            or hypothesis.rejection_reason
            or hypothesis.rejected_at
        ):
            raise PermissionError(
                "new contribution hypotheses must enter as unconfirmed revision-1 drafts"
            )
        connection = self.career_repository._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            source_record, _source_claims, source_fingerprint = (
                _source_snapshot_from_connection(
                    self.career_repository,
                    connection,
                    hypothesis.source_evidence_id,
                    claim_ids=hypothesis.source_claim_ids,
                )
            )
            if (
                source_record.profile_id != hypothesis.profile_id
                or source_fingerprint != hypothesis.source_fingerprint
            ):
                raise ValueError(
                    "contribution hypothesis source binding or fingerprint is invalid"
                )
            requirement_basis = next(
                item
                for item in hypothesis.inference_basis
                if item.get("kind") == "job_requirements"
            )
            current_requirement_ids = _job_requirement_ids_from_connection(
                connection,
                hypothesis.opportunity_id,
            )
            if set(requirement_basis.get("referenceIds", [])) != current_requirement_ids:
                raise ValueError(
                    "contribution hypothesis requirement references are not current"
                )
            if hypothesis.trigger_kind == "jd" and (
                _job_trigger_hash_from_connection(
                    connection,
                    hypothesis.opportunity_id,
                )
                != hypothesis.trigger_text_hash
            ):
                raise ValueError(
                    "contribution hypothesis JD trigger is not the current stored JD"
                )
            cursor = self._insert_hypothesis(connection, hypothesis)
            created = cursor.rowcount == 1
            if created:
                self._insert_event(
                    connection,
                    ContributionHypothesisEvent(
                        event_id=f"contribution_hypothesis_event_{uuid4().hex}",
                        hypothesis_id=hypothesis.hypothesis_id,
                        action="generated",
                        actor=hypothesis.created_by,
                        from_status="",
                        to_status=hypothesis.status,
                        before_fingerprint="",
                        after_fingerprint=_hypothesis_state_fingerprint(hypothesis),
                        metadata={
                            "sourceFingerprint": hypothesis.source_fingerprint,
                            "triggerKind": hypothesis.trigger_kind,
                            "externalWritePerformed": False,
                        },
                    ),
                )
            row = connection.execute(
                "SELECT * FROM candidate_contribution_hypotheses WHERE hypothesis_id = ?",
                (hypothesis.hypothesis_id,),
            ).fetchone()
            if row is None:
                row = connection.execute(
                    """
                    SELECT * FROM candidate_contribution_hypotheses
                    WHERE opportunity_id = ? AND source_evidence_id = ?
                      AND trigger_kind = ? AND trigger_reference = ?
                      AND source_fingerprint = ?
                    """,
                    (
                        hypothesis.opportunity_id,
                        hypothesis.source_evidence_id,
                        hypothesis.trigger_kind,
                        hypothesis.trigger_reference,
                        hypothesis.source_fingerprint,
                    ),
                ).fetchone()
            if row is None:
                raise RuntimeError("贡献假设创建失败")
            result = self._hypothesis_from_row(connection, row)
            connection.commit()
            return result, created
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def get(self, hypothesis_id: str) -> ContributionHypothesis | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_contribution_hypotheses WHERE hypothesis_id = ?",
                (hypothesis_id.strip(),),
            ).fetchone()
            return self._hypothesis_from_row(connection, row) if row else None

    def list(
        self,
        *,
        profile_id: str = "primary",
        opportunity_id: str = "",
        status: str = "",
    ) -> list[ContributionHypothesis]:
        clauses = ["profile_id = ?"]
        parameters: list[object] = [profile_id.strip() or "primary"]
        if opportunity_id.strip():
            clauses.append("opportunity_id = ?")
            parameters.append(opportunity_id.strip())
        if status.strip():
            clauses.append("status = ?")
            parameters.append(status.strip())
        sql = (
            "SELECT * FROM candidate_contribution_hypotheses WHERE "
            + " AND ".join(clauses)
            + " ORDER BY updated_at DESC, hypothesis_id"
        )
        with self.career_repository._connection() as connection:
            return [
                self._hypothesis_from_row(connection, row)
                for row in connection.execute(sql, parameters).fetchall()
            ]

    def transition(
        self,
        current: ContributionHypothesis,
        updated: ContributionHypothesis,
        *,
        action: str,
        actor: str,
        metadata: dict[str, Any] | None = None,
        learning_tasks: list[HypothesisLearningTask] | None = None,
    ) -> ContributionHypothesis:
        current.validate()
        updated.validate()
        if updated.hypothesis_id != current.hypothesis_id:
            raise ValueError("贡献假设转换不能改变标识")
        if updated.revision != current.revision + 1:
            raise ValueError("贡献假设转换必须将修订号增加1")
        if actor != "user":
            raise PermissionError("only the user may mutate a contribution hypothesis")
        target_status_by_action = {
            "edited": "draft",
            "marked_needs_review": "needs_review",
            "confirmed_with_use_scopes": "confirmed",
            "rejected": "rejected",
        }
        if target_status_by_action.get(action) != updated.status:
            raise ValueError("contribution hypothesis transition action/status mismatch")
        if current.status == "rejected":
            raise ValueError("a rejected contribution hypothesis cannot be resurrected")
        immutable_fields = (
            "profile_id",
            "opportunity_id",
            "source_evidence_id",
            "source_claim_ids",
            "source_fingerprint",
            "trigger_kind",
            "trigger_reference",
            "trigger_text_hash",
            "title",
            "inference_basis",
            "created_by",
            "created_at",
        )
        if any(
            getattr(current, field_name) != getattr(updated, field_name)
            for field_name in immutable_fields
        ):
            raise ValueError("contribution hypothesis source and trigger bindings are immutable")
        supplied_metadata = dict(metadata or {})
        if action == "confirmed_with_use_scopes":
            if supplied_metadata != {"useScopes": updated.use_scopes}:
                raise ValueError("confirmation metadata must exactly match granted scopes")
        elif action == "rejected":
            reason_hash = str(supplied_metadata.get("reasonHash", ""))
            if set(supplied_metadata) != {"reasonHash"} or not re.fullmatch(
                r"[0-9a-f]{64}", reason_hash
            ):
                raise ValueError("rejection metadata must contain only a reason hash")
        elif supplied_metadata:
            raise ValueError("this contribution hypothesis action accepts no metadata")
        if learning_tasks and action != "marked_needs_review":
            raise ValueError("learning tasks may only be created by the review transition")
        connection = self.career_repository._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            database_row = connection.execute(
                """
                SELECT * FROM candidate_contribution_hypotheses
                WHERE hypothesis_id = ?
                """,
                (current.hypothesis_id,),
            ).fetchone()
            if database_row is None:
                raise ValueError("贡献假设不存在")
            database_current = self._hypothesis_from_row(connection, database_row)
            if _hypothesis_state_fingerprint(database_current) != (
                _hypothesis_state_fingerprint(current)
            ):
                raise RuntimeError(
                    "contribution hypothesis current state was forged or became stale"
                )
            guarded_source: tuple[object, list[object], str] | None = None
            if action in {
                "edited",
                "marked_needs_review",
                "confirmed_with_use_scopes",
            }:
                record, claims, source_fingerprint = _source_snapshot_from_connection(
                    self.career_repository,
                    connection,
                    current.source_evidence_id,
                    claim_ids=current.source_claim_ids,
                )
                if (
                    record.profile_id != current.profile_id
                    or source_fingerprint != current.source_fingerprint
                ):
                    raise RuntimeError(
                        "candidate evidence changed before the hypothesis transition"
                    )
                if _source_is_superseded_from_connection(
                    self.career_repository,
                    connection,
                    current.source_evidence_id,
                    current.profile_id,
                ):
                    raise RuntimeError(
                        "candidate evidence was superseded before the hypothesis transition"
                    )
                if current.trigger_kind == "jd" and (
                    _job_trigger_hash_from_connection(
                        connection,
                        current.opportunity_id,
                    )
                    != current.trigger_text_hash
                ):
                    raise RuntimeError(
                        "the JD or structured requirements changed; regenerate the hypothesis"
                    )
                requirement_basis = next(
                    item
                    for item in current.inference_basis
                    if item.get("kind") == "job_requirements"
                )
                if set(requirement_basis.get("referenceIds", [])) != (
                    _job_requirement_ids_from_connection(
                        connection,
                        current.opportunity_id,
                    )
                ):
                    raise RuntimeError(
                        "the structured requirement bindings changed; regenerate the hypothesis"
                    )
                guarded_source = (record, claims, source_fingerprint)
            if action == "confirmed_with_use_scopes":
                assert guarded_source is not None
                record, claims, _source_fingerprint = guarded_source
                if _status_value(record.status) != (
                    CandidateEvidenceStatus.USER_CONFIRMED.value
                ) or any(
                    _status_value(claim.status)
                    != CandidateEvidenceStatus.USER_CONFIRMED.value
                    for claim in claims
                ):
                    raise ValueError(
                        "all bound candidate evidence and claims require user confirmation"
                    )
                unavailable_scopes = {
                    scope
                    for scope in updated.use_scopes
                    if any(scope not in claim.use_scopes for claim in claims)
                }
                if unavailable_scopes:
                    raise PermissionError(
                        "hypothesis scopes cannot elevate bound candidate-claim scopes: "
                        + ", ".join(sorted(unavailable_scopes))
                    )
                if _EXTERNAL_FACT_SCOPES.intersection(updated.use_scopes) and any(
                    _contains_private_locator(value)
                    for claim in claims
                    for value in (
                        claim.statement,
                        claim.canonical_name,
                        *claim.skills,
                        *claim.metrics,
                    )
                ):
                    raise PermissionError(
                        "private paths or credential-like values cannot enter external fact scopes"
                    )
            # Revoke old grants before the parent leaves ``confirmed``.  The
            # transaction restores them if the following CAS fails.
            connection.execute(
                "DELETE FROM candidate_contribution_hypothesis_scopes WHERE hypothesis_id = ?",
                (updated.hypothesis_id,),
            )
            cursor = connection.execute(
                """
                UPDATE candidate_contribution_hypotheses SET
                    source_claim_ids_json = ?, source_fingerprint = ?,
                    trigger_kind = ?, trigger_reference = ?, trigger_text_hash = ?,
                    title = ?, hypothesis_text = ?, inference_basis_json = ?,
                    confidence = ?, follow_up_points_json = ?, review_topics_json = ?,
                    minimal_verification_tasks_json = ?, status = ?, revision = ?,
                    confirmed_by = ?, rejection_reason = ?, updated_at = ?,
                    confirmed_at = ?, rejected_at = ?
                WHERE hypothesis_id = ? AND revision = ?
                """,
                (
                    _json(updated.source_claim_ids),
                    updated.source_fingerprint,
                    updated.trigger_kind,
                    updated.trigger_reference,
                    updated.trigger_text_hash,
                    updated.title,
                    updated.hypothesis_text,
                    _json(updated.inference_basis),
                    updated.confidence,
                    _json(updated.follow_up_points),
                    _json(updated.review_topics),
                    _json(updated.minimal_verification_tasks),
                    updated.status,
                    updated.revision,
                    updated.confirmed_by,
                    updated.rejection_reason,
                    updated.updated_at,
                    updated.confirmed_at,
                    updated.rejected_at,
                    current.hypothesis_id,
                    current.revision,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("贡献假设已被其他操作更新，请刷新后重试")
            connection.execute(
                "DELETE FROM candidate_contribution_hypothesis_scopes WHERE hypothesis_id = ?",
                (updated.hypothesis_id,),
            )
            for scope in updated.use_scopes:
                connection.execute(
                    """
                    INSERT INTO candidate_contribution_hypothesis_scopes(
                        hypothesis_id, use_scope, granted_by, granted_at
                    ) VALUES (?, ?, 'user', ?)
                    """,
                    (updated.hypothesis_id, scope, updated.confirmed_at),
                )
            for task in learning_tasks or []:
                task.validate()
                if (
                    task.hypothesis_id != updated.hypothesis_id
                    or task.source_fingerprint != updated.source_fingerprint
                    or task.status != "pending"
                    or task.revision != 1
                ):
                    raise ValueError("learning task binding or initial state is invalid")
                connection.execute(
                    """
                    INSERT OR IGNORE INTO candidate_hypothesis_learning_tasks(
                        task_id, hypothesis_id, task_kind, content,
                        source_fingerprint, status, revision, completion_evidence,
                        created_at, updated_at, completed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task.task_id,
                        task.hypothesis_id,
                        task.task_kind,
                        task.content,
                        task.source_fingerprint,
                        task.status,
                        task.revision,
                        task.completion_evidence,
                        task.created_at,
                        task.updated_at,
                        task.completed_at,
                    ),
                )
            self._insert_event(
                connection,
                ContributionHypothesisEvent(
                    event_id=f"contribution_hypothesis_event_{uuid4().hex}",
                    hypothesis_id=updated.hypothesis_id,
                    action=action,
                    actor=actor,
                    from_status=current.status,
                    to_status=updated.status,
                    before_fingerprint=_hypothesis_state_fingerprint(current),
                    after_fingerprint=_hypothesis_state_fingerprint(updated),
                    metadata={
                        **supplied_metadata,
                        "externalWritePerformed": False,
                    },
                ),
            )
            row = connection.execute(
                "SELECT * FROM candidate_contribution_hypotheses WHERE hypothesis_id = ?",
                (updated.hypothesis_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("贡献假设转换后无法读取")
            result = self._hypothesis_from_row(connection, row)
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def list_tasks(self, hypothesis_id: str = "") -> list[HypothesisLearningTask]:
        sql = "SELECT * FROM candidate_hypothesis_learning_tasks"
        parameters: tuple[object, ...] = ()
        if hypothesis_id.strip():
            sql += " WHERE hypothesis_id = ?"
            parameters = (hypothesis_id.strip(),)
        sql += " ORDER BY created_at, task_id"
        with self.career_repository._connection() as connection:
            return [
                self._task_from_row(row)
                for row in connection.execute(sql, parameters).fetchall()
            ]

    def complete_task(
        self,
        task_id: str,
        *,
        expected_revision: int,
        completion_evidence: str,
        actor: str,
    ) -> HypothesisLearningTask:
        if actor != "user":
            raise PermissionError("only the user may complete a hypothesis learning task")
        evidence = completion_evidence.strip()
        if not evidence or len(evidence) > 2000:
            raise ValueError("复习完成证据不能为空且不能超过2000个字符")
        now = utc_now_iso()
        connection = self.career_repository._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM candidate_hypothesis_learning_tasks WHERE task_id = ?",
                (task_id.strip(),),
            ).fetchone()
            if row is None:
                raise ValueError("复习任务不存在")
            current = self._task_from_row(row)
            hypothesis_row = connection.execute(
                "SELECT * FROM candidate_contribution_hypotheses WHERE hypothesis_id = ?",
                (current.hypothesis_id,),
            ).fetchone()
            if hypothesis_row is None:
                raise RuntimeError("复习任务关联的贡献假设不存在")
            hypothesis = self._hypothesis_from_row(connection, hypothesis_row)
            _record, _claims, source_fingerprint = _source_snapshot_from_connection(
                self.career_repository,
                connection,
                hypothesis.source_evidence_id,
                claim_ids=hypothesis.source_claim_ids,
            )
            if (
                source_fingerprint != hypothesis.source_fingerprint
                or current.source_fingerprint != hypothesis.source_fingerprint
                or _source_is_superseded_from_connection(
                    self.career_repository,
                    connection,
                    hypothesis.source_evidence_id,
                    hypothesis.profile_id,
                )
            ):
                raise RuntimeError(
                    "learning task source changed or was superseded; regenerate the hypothesis"
                )
            if hypothesis.trigger_kind == "jd" and (
                _job_trigger_hash_from_connection(
                    connection,
                    hypothesis.opportunity_id,
                )
                != hypothesis.trigger_text_hash
            ):
                raise RuntimeError(
                    "learning task JD context changed; regenerate the hypothesis"
                )
            cursor = connection.execute(
                """
                UPDATE candidate_hypothesis_learning_tasks
                SET status = 'completed', revision = revision + 1,
                    completion_evidence = ?, updated_at = ?, completed_at = ?
                WHERE task_id = ? AND revision = ? AND status = 'pending'
                """,
                (evidence, now, now, current.task_id, expected_revision),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("复习任务已被其他操作更新或不再待完成")
            updated_row = connection.execute(
                "SELECT * FROM candidate_hypothesis_learning_tasks WHERE task_id = ?",
                (current.task_id,),
            ).fetchone()
            if updated_row is None:
                raise RuntimeError("复习任务完成后无法读取")
            updated = self._task_from_row(updated_row)
            state_fingerprint = _hypothesis_state_fingerprint(hypothesis)
            self._insert_event(
                connection,
                ContributionHypothesisEvent(
                    event_id=f"contribution_hypothesis_event_{uuid4().hex}",
                    hypothesis_id=hypothesis.hypothesis_id,
                    action="learning_task_completed",
                    actor="user",
                    from_status=hypothesis.status,
                    to_status=hypothesis.status,
                    before_fingerprint=state_fingerprint,
                    after_fingerprint=state_fingerprint,
                    metadata={
                        "taskId": updated.task_id,
                        "completionEvidenceHash": sha256(
                            evidence.encode("utf-8")
                        ).hexdigest(),
                        "externalWritePerformed": False,
                    },
                ),
            )
            connection.commit()
            return updated
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def list_events(self, hypothesis_id: str) -> list[dict[str, Any]]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_contribution_hypothesis_events
                WHERE hypothesis_id = ? ORDER BY rowid
                """,
                (hypothesis_id.strip(),),
            ).fetchall()
        events = [
            {
                "eventId": str(row["event_id"]),
                "hypothesisId": str(row["hypothesis_id"]),
                "action": str(row["action"]),
                "actor": str(row["actor"]),
                "fromStatus": str(row["from_status"]),
                "toStatus": str(row["to_status"]),
                "beforeFingerprint": str(row["before_fingerprint"]),
                "afterFingerprint": str(row["after_fingerprint"]),
                "metadata": dict(json.loads(row["metadata_json"])),
                "createdAt": str(row["created_at"]),
            }
            for row in rows
        ]
        previous_after = ""
        for index, event in enumerate(events):
            if index == 0:
                if event["action"] != "generated" or event["beforeFingerprint"]:
                    raise RuntimeError("contribution hypothesis event origin is invalid")
            elif event["beforeFingerprint"] != previous_after:
                raise RuntimeError("contribution hypothesis event fingerprint chain is broken")
            if _contains_private_locator(_json(event["metadata"])):
                raise RuntimeError("contribution hypothesis event metadata leaks private data")
            previous_after = event["afterFingerprint"]
        return events


class CandidateContributionHypothesisService:
    """Create job-specific memory aids while keeping the fact master unchanged."""

    def __init__(
        self,
        career_repository: CareerRepository,
        *,
        reasoner: ContributionHypothesisReasoner | None = None,
    ) -> None:
        self.career_repository = career_repository
        self.repository = ContributionHypothesisRepository(career_repository)
        self.positioning = InterviewEvidencePositioningService(career_repository)
        self.reasoner = reasoner

    def _source_snapshot(
        self,
        source_evidence_id: str,
        *,
        claim_ids: list[str] | None = None,
    ) -> tuple[object, list[object], str]:
        connection = self.career_repository._connect()
        try:
            connection.execute("BEGIN")
            result = _source_snapshot_from_connection(
                self.career_repository,
                connection,
                source_evidence_id,
                claim_ids=claim_ids,
            )
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _source_is_superseded(self, source_evidence_id: str, profile_id: str) -> bool:
        connection = self.career_repository._connect()
        try:
            connection.execute("BEGIN")
            result = _source_is_superseded_from_connection(
                self.career_repository,
                connection,
                source_evidence_id,
                profile_id,
            )
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _reasoner_payload(
        payload: dict[str, Any],
        *,
        allowed_claim_ids: set[str],
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("贡献假设推理器必须返回JSON对象")
        referenced = payload.get("sourceClaimIds", sorted(allowed_claim_ids))
        source_claim_ids = _bounded_strings(
            referenced,
            "推理器来源声明",
            maximum_items=100,
            maximum_length=160,
        )
        if not source_claim_ids or not set(source_claim_ids).issubset(allowed_claim_ids):
            raise ValueError("贡献假设推理器引用了未提供的候选人声明")
        confidence = payload.get("confidence")
        if type(confidence) is not int or not 0 <= confidence <= 100:
            raise ValueError("贡献假设推理器置信度必须是0到100的整数")
        hypothesis_text = str(payload.get("hypothesisText", "")).strip()
        if not hypothesis_text or len(hypothesis_text) > 4000:
            raise ValueError("贡献假设推理器内容为空或过长")
        if _contains_private_locator(hypothesis_text):
            raise ValueError("contribution hypothesis reasoner output contains private data")
        result = {
            "sourceClaimIds": source_claim_ids,
            "hypothesisText": hypothesis_text,
            "confidence": confidence,
            "followUpPoints": _bounded_strings(
                payload.get("followUpPoints", []), "推理器可能追问"
            ),
            "reviewTopics": _bounded_strings(
                payload.get("reviewTopics", []), "推理器复习内容"
            ),
            "minimalVerificationTasks": _bounded_strings(
                payload.get("minimalVerificationTasks", []), "推理器最小验证任务"
            ),
        }
        if any(
            _contains_private_locator(value)
            for key in (
                "followUpPoints",
                "reviewTopics",
                "minimalVerificationTasks",
            )
            for value in result[key]
        ):
            raise ValueError("contribution hypothesis reasoner output contains private data")
        return result

    def generate_for_opportunity(
        self,
        opportunity_id: str,
        *,
        source_evidence_ids: list[str] | None = None,
        trigger_kind: str = "jd",
        trigger_reference: str = "",
        trigger_text: str = "",
        created_by: str = "system",
    ) -> list[dict[str, Any]]:
        opportunity = self.career_repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise ValueError("岗位不存在，无法生成候选贡献假设")
        if trigger_kind not in {"jd", "hr_question", "interview_direction"}:
            raise ValueError("贡献假设触发类型无效")
        if created_by not in {"system", "codex", "user"}:
            raise ValueError("贡献假设创建者无效")
        requirements = self.career_repository.list_job_requirements(
            opportunity.opportunity_id
        )
        canonical_job_trigger = _job_trigger_text(opportunity, requirements)
        supplied_trigger_text = trigger_text.strip()
        if trigger_kind == "jd":
            if supplied_trigger_text and supplied_trigger_text != canonical_job_trigger:
                raise ValueError("JD trigger text must match the current stored opportunity")
            effective_trigger_text = canonical_job_trigger
            default_reference = f"job:{opportunity.opportunity_id}"
            if not _SAFE_TRIGGER_REFERENCE_PATTERN.fullmatch(default_reference):
                default_reference = (
                    "jobref:"
                    + semantic_fingerprint(
                        {"opportunityId": opportunity.opportunity_id}
                    )[:24]
                )
        else:
            if not supplied_trigger_text:
                raise ValueError("HR question and interview direction require trigger text")
            effective_trigger_text = supplied_trigger_text
            default_reference = (
                f"{trigger_kind}:"
                f"{sha256(effective_trigger_text.encode('utf-8')).hexdigest()[:24]}"
            )
        if not effective_trigger_text:
            raise ValueError("贡献假设触发文本不能为空")
        if _contains_private_locator(effective_trigger_text):
            raise ValueError(
                "trigger text must not contain a private path or credential-like value"
            )
        trigger_text_hash = sha256(effective_trigger_text.encode("utf-8")).hexdigest()
        normalized_trigger_reference = _trigger_reference_with_content(
            trigger_reference.strip() or default_reference,
            trigger_text_hash,
        )
        positioning = self.positioning.build(opportunity.opportunity_id)
        positioned_items = {
            str(item.get("evidenceId", "")): item
            for item in positioning.get("evidenceItems", [])
            if isinstance(item, dict)
        }
        records = self.career_repository.list_candidate_evidence_records(
            profile_id="primary"
        )
        selected_ids = set(source_evidence_ids or [])
        if selected_ids:
            missing = selected_ids - {record.evidence_id for record in records}
            if missing:
                raise ValueError("指定的候选人证据不存在")
        candidates = [
            record
            for record in records
            if (not selected_ids or record.evidence_id in selected_ids)
            and record.evidence_type in {"project", "publication", "work"}
            and _status_value(record.status) != CandidateEvidenceStatus.REJECTED.value
        ]
        existing_hypotheses = self.repository.list(
            profile_id="primary",
            opportunity_id=opportunity.opportunity_id,
        )
        results: list[dict[str, Any]] = []
        for record in candidates:
            source_record, source_claims, source_fingerprint = self._source_snapshot(
                record.evidence_id
            )
            cached = None
            for hypothesis in existing_hypotheses:
                if not (
                    hypothesis.source_evidence_id == record.evidence_id
                    and hypothesis.trigger_kind == trigger_kind
                    and hypothesis.trigger_reference == normalized_trigger_reference
                    and hypothesis.trigger_text_hash == trigger_text_hash
                    and hypothesis.status != "rejected"
                ):
                    continue
                try:
                    cached_source_fingerprint = self._source_snapshot(
                        hypothesis.source_evidence_id,
                        claim_ids=hypothesis.source_claim_ids,
                    )[2]
                except ValueError:
                    continue
                if cached_source_fingerprint == hypothesis.source_fingerprint:
                    cached = hypothesis
                    break
            if cached is not None:
                results.append({"hypothesis": cached.to_dict(), "created": False})
                continue
            item = positioned_items.get(record.evidence_id, {})
            claim_ids = [claim.claim_id for claim in source_claims]
            relevance = int(item.get("relevanceScore", 40) or 40)
            if _status_value(source_record.status) != CandidateEvidenceStatus.USER_CONFIRMED.value:
                relevance = min(relevance, 60)
            default_review = _bounded_strings(
                list(item.get("relearnChecklist", [])), "复习内容"
            )
            default_follow_up = _bounded_strings(
                list(item.get("deepDiveQuestions", [])), "可能追问"
            )
            default_minimum = [
                f"核对“{source_record.title}”中本人的具体分工与边界",
                "找回至少一项可复查的实现、实验、论文段落或测试记录",
                "用自己的话复述方案选择、结果与局限，不能只背岗位关键词",
            ]
            role_angle = str(item.get("roleAngle", "")).strip() or (
                f"围绕{opportunity.job_title}筛选最相关的技术、难点和可验证结果"
            )
            safe_source_title = (
                "所选候选人证据"
                if _contains_private_locator(source_record.title)
                else source_record.title
            )
            if _contains_private_locator(role_angle):
                role_angle = "围绕岗位要求梳理技术、难点和可验证结果"
            generated = {
                "sourceClaimIds": claim_ids,
                "hypothesisText": (
                    f"候选贡献假设：针对“{opportunity.job_title}”，可优先用"
                    f"“{safe_source_title}”说明{role_angle}。具体本人贡献范围"
                    "必须以绑定的候选人原子声明为准。"
                ),
                "confidence": max(0, min(100, relevance)),
                "followUpPoints": default_follow_up,
                "reviewTopics": default_review,
                "minimalVerificationTasks": default_minimum,
            }
            if self.reasoner is not None:
                reasoner_context = {
                    "policy": {
                        "outputIsDraftInference": True,
                        "mayNotInventCandidateFacts": True,
                        "mayOnlyReferenceProvidedClaimIds": True,
                    },
                    "opportunity": {
                        "opportunityId": opportunity.opportunity_id,
                        "companyName": (
                            "[private company label redacted]"
                            if _contains_private_locator(opportunity.company_name)
                            else opportunity.company_name
                        ),
                        "jobTitle": (
                            "[private job label redacted]"
                            if _contains_private_locator(opportunity.job_title)
                            else opportunity.job_title
                        ),
                        "triggerKind": trigger_kind,
                        "triggerText": effective_trigger_text,
                    },
                    "requirements": [
                        {
                            "requirementId": requirement.requirement_id,
                            "category": requirement.category,
                            "canonicalName": requirement.canonical_name,
                            "text": requirement.requirement_text,
                        }
                        for requirement in requirements
                    ],
                    "source": {
                        "evidenceId": source_record.evidence_id,
                        "evidenceType": source_record.evidence_type,
                        "title": safe_source_title,
                        "status": _status_value(source_record.status),
                        "claims": [
                            {
                                "claimId": claim.claim_id,
                                "claimType": claim.claim_type,
                                "statement": (
                                    "[private candidate detail redacted]"
                                    if _contains_private_locator(claim.statement)
                                    else claim.statement
                                ),
                                "status": _status_value(claim.status),
                            }
                            for claim in source_claims
                        ],
                    },
                }
                generated = self._reasoner_payload(
                    self.reasoner.generate_contribution_hypothesis(reasoner_context),
                    allowed_claim_ids=set(claim_ids),
                )
            bound_claim_ids = list(generated["sourceClaimIds"])
            source_record, source_claims, source_fingerprint = self._source_snapshot(
                record.evidence_id,
                claim_ids=bound_claim_ids,
            )
            identity_material = {
                "opportunityId": opportunity.opportunity_id,
                "sourceEvidenceId": record.evidence_id,
                "triggerKind": trigger_kind,
                "triggerReference": normalized_trigger_reference,
                "triggerTextHash": trigger_text_hash,
                "sourceFingerprint": source_fingerprint,
            }
            identity_hash = semantic_fingerprint(identity_material)
            now = utc_now_iso()
            hypothesis = ContributionHypothesis(
                hypothesis_id=f"candidate_contribution_hypothesis_{identity_hash[:32]}",
                profile_id=source_record.profile_id,
                opportunity_id=opportunity.opportunity_id,
                source_evidence_id=source_record.evidence_id,
                source_claim_ids=bound_claim_ids,
                source_fingerprint=source_fingerprint,
                trigger_kind=trigger_kind,
                trigger_reference=normalized_trigger_reference,
                trigger_text_hash=trigger_text_hash,
                title=f"{source_record.title} × {opportunity.job_title}",
                hypothesis_text=str(generated["hypothesisText"]),
                inference_basis=[
                    {
                        "kind": "candidate_claims",
                        "referenceIds": bound_claim_ids,
                        "sourceEvidenceId": source_record.evidence_id,
                        "sourceStatus": _status_value(source_record.status),
                    },
                    {
                        "kind": "job_requirements",
                        "referenceIds": [
                            requirement.requirement_id for requirement in requirements
                        ],
                        "opportunityId": opportunity.opportunity_id,
                    },
                    {
                        "kind": "positioning_inference",
                        "matchedTerms": list(item.get("matchedTerms", [])),
                        "primaryFocus": str(item.get("primaryFocus", "")),
                        "notCandidateFact": True,
                    },
                ],
                confidence=int(generated["confidence"]),
                follow_up_points=list(generated["followUpPoints"]),
                review_topics=list(generated["reviewTopics"]),
                minimal_verification_tasks=list(
                    generated["minimalVerificationTasks"]
                ),
                status="draft",
                use_scopes=[],
                created_by=created_by,
                created_at=now,
                updated_at=now,
            )
            saved, created = self.repository.create(hypothesis)
            results.append({"hypothesis": saved.to_dict(), "created": created})
        return results

    def edit(
        self,
        hypothesis_id: str,
        *,
        expected_revision: int,
        hypothesis_text: str,
        confidence: int,
        follow_up_points: list[str],
        review_topics: list[str],
        minimal_verification_tasks: list[str],
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("只有用户可以编辑贡献假设")
        current = self.repository.get(hypothesis_id)
        if current is None:
            raise ValueError("贡献假设不存在")
        if current.revision != expected_revision:
            raise RuntimeError("贡献假设已被其他操作更新，请刷新后重试")
        if current.status == "rejected":
            raise ValueError("a rejected contribution hypothesis cannot be edited")
        text = hypothesis_text.strip()
        if not text or len(text) > 4000:
            raise ValueError("贡献假设内容不能为空且不能超过4000个字符")
        if type(confidence) is not int or not 0 <= confidence <= 100:
            raise ValueError("贡献假设置信度必须是0到100的整数")
        now = utc_now_iso()
        updated = replace(
            current,
            hypothesis_text=text,
            confidence=confidence,
            follow_up_points=_bounded_strings(follow_up_points, "可能追问"),
            review_topics=_bounded_strings(review_topics, "复习内容"),
            minimal_verification_tasks=_bounded_strings(
                minimal_verification_tasks, "最小验证任务"
            ),
            status="draft",
            use_scopes=[],
            revision=current.revision + 1,
            confirmed_by="",
            rejection_reason="",
            updated_at=now,
            confirmed_at="",
            rejected_at="",
        )
        return self.repository.transition(
            current,
            updated,
            action="edited",
            actor="user",
        ).to_dict()

    def mark_needs_review(
        self,
        hypothesis_id: str,
        *,
        expected_revision: int,
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("只有用户可以标记需要复习")
        current = self.repository.get(hypothesis_id)
        if current is None:
            raise ValueError("贡献假设不存在")
        if current.revision != expected_revision:
            raise RuntimeError("贡献假设已被其他操作更新，请刷新后重试")
        if current.status == "rejected":
            raise ValueError("已拒绝贡献假设不能标记为需要复习")
        now = utc_now_iso()
        updated = replace(
            current,
            status="needs_review",
            use_scopes=[],
            revision=current.revision + 1,
            confirmed_by="",
            rejection_reason="",
            updated_at=now,
            confirmed_at="",
            rejected_at="",
        )
        task_material = [
            *(('review_checklist', value) for value in current.review_topics),
            *(('deep_dive_question', value) for value in current.follow_up_points),
            *(
                ('minimal_verification', value)
                for value in current.minimal_verification_tasks
            ),
        ]
        if not task_material:
            task_material = [
                (
                    "minimal_verification",
                    "核对本人分工、关键选择、可验证结果和已遗忘细节",
                )
            ]
        tasks = [
            HypothesisLearningTask(
                task_id=(
                    "candidate_hypothesis_learning_task_"
                    + semantic_fingerprint(
                        {
                            "hypothesisId": current.hypothesis_id,
                            "kind": kind,
                            "content": content,
                            "sourceFingerprint": current.source_fingerprint,
                        }
                    )[:32]
                ),
                hypothesis_id=current.hypothesis_id,
                task_kind=kind,
                content=content,
                source_fingerprint=current.source_fingerprint,
                created_at=now,
                updated_at=now,
            )
            for kind, content in task_material
        ]
        saved = self.repository.transition(
            current,
            updated,
            action="marked_needs_review",
            actor="user",
            learning_tasks=tasks,
        )
        return {
            "hypothesis": saved.to_dict(),
            "learningTasks": [
                task.to_dict()
                for task in self.repository.list_tasks(saved.hypothesis_id)
            ],
        }

    def confirm(
        self,
        hypothesis_id: str,
        *,
        expected_revision: int,
        use_scopes: list[str],
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("只有用户可以确认贡献假设")
        scopes = _bounded_strings(
            use_scopes,
            "贡献假设用途",
            maximum_items=len(CONTRIBUTION_HYPOTHESIS_USE_SCOPES),
            maximum_length=50,
        )
        if not scopes or any(
            scope not in CONTRIBUTION_HYPOTHESIS_USE_SCOPES for scope in scopes
        ):
            raise ValueError("用户必须明确选择至少一个有效用途")
        current = self.repository.get(hypothesis_id)
        if current is None:
            raise ValueError("贡献假设不存在")
        if current.revision != expected_revision:
            raise RuntimeError("贡献假设已被其他操作更新，请刷新后重试")
        if current.status == "rejected":
            raise ValueError("已拒绝贡献假设不能确认")
        record, claims, source_fingerprint = self._source_snapshot(
            current.source_evidence_id,
            claim_ids=current.source_claim_ids,
        )
        if source_fingerprint != current.source_fingerprint:
            raise RuntimeError("来源候选人事实已变化，请重新生成贡献假设")
        if self._source_is_superseded(current.source_evidence_id, current.profile_id):
            raise RuntimeError("来源候选人证据已被替代，请重新生成贡献假设")
        if _status_value(record.status) != CandidateEvidenceStatus.USER_CONFIRMED.value:
            raise ValueError("必须先由本人确认来源候选人证据")
        if any(
            _status_value(claim.status) != CandidateEvidenceStatus.USER_CONFIRMED.value
            for claim in claims
        ):
            raise ValueError("贡献假设绑定的来源声明尚未全部由本人确认")
        unavailable_scopes = {
            scope
            for scope in scopes
            if any(scope not in claim.use_scopes for claim in claims)
        }
        if unavailable_scopes:
            raise PermissionError(
                "first grant the bound atomic candidate claims these scopes; "
                "a contribution hypothesis cannot elevate them: "
                + ", ".join(sorted(unavailable_scopes))
            )
        now = utc_now_iso()
        updated = replace(
            current,
            status="confirmed",
            use_scopes=sorted(set(scopes)),
            revision=current.revision + 1,
            confirmed_by="user",
            rejection_reason="",
            updated_at=now,
            confirmed_at=now,
            rejected_at="",
        )
        saved = self.repository.transition(
            current,
            updated,
            action="confirmed_with_use_scopes",
            actor="user",
            metadata={"useScopes": sorted(set(scopes))},
        )
        return {
            "hypothesis": saved.to_dict(),
            "recruiterChatExplanation": (
                "允许回复草稿引用；不会因此直接发送"
                if "recruiter_chat" in scopes
                else "未授权回复草稿引用"
            ),
            "externalWritePerformed": False,
        }

    def reject(
        self,
        hypothesis_id: str,
        *,
        expected_revision: int,
        reason: str,
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("只有用户可以拒绝贡献假设")
        rejection_reason = reason.strip()
        if not rejection_reason or len(rejection_reason) > 1000:
            raise ValueError("拒绝原因不能为空且不能超过1000个字符")
        current = self.repository.get(hypothesis_id)
        if current is None:
            raise ValueError("贡献假设不存在")
        if current.revision != expected_revision:
            raise RuntimeError("贡献假设已被其他操作更新，请刷新后重试")
        now = utc_now_iso()
        updated = replace(
            current,
            status="rejected",
            use_scopes=[],
            revision=current.revision + 1,
            confirmed_by="",
            rejection_reason=rejection_reason,
            updated_at=now,
            confirmed_at="",
            rejected_at=now,
        )
        return self.repository.transition(
            current,
            updated,
            action="rejected",
            actor="user",
            metadata={"reasonHash": sha256(rejection_reason.encode("utf-8")).hexdigest()},
        ).to_dict()

    def complete_learning_task(
        self,
        task_id: str,
        *,
        expected_revision: int,
        completion_evidence: str,
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("只有用户可以标记复习任务完成")
        return self.repository.complete_task(
            task_id,
            expected_revision=expected_revision,
            completion_evidence=completion_evidence,
            actor="user",
        ).to_dict()

    def authorized_snapshot(
        self,
        opportunity_id: str,
        *,
        purpose: str,
        profile_id: str = "primary",
        trigger_kind: str = "jd",
        trigger_reference: str = "",
        trigger_text_hash: str = "",
    ) -> dict[str, Any]:
        if purpose not in CONTRIBUTION_HYPOTHESIS_USE_SCOPES:
            raise ValueError("贡献假设使用目的无效")
        if trigger_kind not in {"jd", "hr_question", "interview_direction"}:
            raise ValueError("contribution hypothesis trigger kind is invalid")
        normalized_opportunity_id = opportunity_id.strip()
        normalized_profile_id = profile_id.strip() or "primary"
        normalized_trigger_reference = trigger_reference.strip()
        normalized_trigger_text_hash = trigger_text_hash.strip().casefold()
        if normalized_trigger_reference and not (
            _STORED_TRIGGER_REFERENCE_PATTERN.fullmatch(
                normalized_trigger_reference
            )
        ):
            raise ValueError("trigger reference must be a safe opaque identifier")
        if normalized_trigger_text_hash and not re.fullmatch(
            r"[0-9a-f]{64}", normalized_trigger_text_hash
        ):
            raise ValueError("trigger text hash must be a SHA-256 digest")
        if trigger_kind != "jd" and (
            not normalized_trigger_reference or not normalized_trigger_text_hash
        ):
            raise ValueError(
                "HR/interview snapshots require an exact trigger reference and hash"
            )

        authorized: list[dict[str, Any]] = []
        stale_ids: list[str] = []
        context_mismatch_ids: list[str] = []
        permission_revoked_ids: list[str] = []
        privacy_blocked_ids: list[str] = []
        connection = self.career_repository._connect()
        try:
            connection.execute("BEGIN")
            current_trigger_hash = normalized_trigger_text_hash
            if trigger_kind == "jd":
                current_trigger_hash = _job_trigger_hash_from_connection(
                    connection,
                    normalized_opportunity_id,
                )
                if (
                    normalized_trigger_text_hash
                    and normalized_trigger_text_hash != current_trigger_hash
                ):
                    raise ValueError(
                        "the supplied JD trigger hash is not the current stored JD"
                    )
            rows = connection.execute(
                """
                SELECT * FROM candidate_contribution_hypotheses
                WHERE profile_id = ? AND opportunity_id = ? AND status = 'confirmed'
                ORDER BY updated_at DESC, hypothesis_id
                """,
                (normalized_profile_id, normalized_opportunity_id),
            ).fetchall()
            for row in rows:
                hypothesis = self.repository._hypothesis_from_row(connection, row)
                if purpose not in hypothesis.use_scopes:
                    continue
                if hypothesis.trigger_kind != trigger_kind:
                    context_mismatch_ids.append(hypothesis.hypothesis_id)
                    continue
                if trigger_kind == "jd":
                    if hypothesis.trigger_text_hash != current_trigger_hash:
                        stale_ids.append(hypothesis.hypothesis_id)
                        continue
                    if (
                        normalized_trigger_reference
                        and hypothesis.trigger_reference
                        != normalized_trigger_reference
                    ):
                        context_mismatch_ids.append(hypothesis.hypothesis_id)
                        continue
                elif (
                    hypothesis.trigger_reference != normalized_trigger_reference
                    or hypothesis.trigger_text_hash != current_trigger_hash
                ):
                    context_mismatch_ids.append(hypothesis.hypothesis_id)
                    continue
                try:
                    record, claims, source_fingerprint = (
                        _source_snapshot_from_connection(
                            self.career_repository,
                            connection,
                            hypothesis.source_evidence_id,
                            claim_ids=hypothesis.source_claim_ids,
                        )
                    )
                except ValueError:
                    stale_ids.append(hypothesis.hypothesis_id)
                    continue
                if any(purpose not in claim.use_scopes for claim in claims):
                    permission_revoked_ids.append(hypothesis.hypothesis_id)
                    continue
                if purpose in _EXTERNAL_FACT_SCOPES and any(
                    _contains_private_locator(value)
                    for claim in claims
                    for value in (
                        claim.statement,
                        claim.canonical_name,
                        *claim.skills,
                        *claim.metrics,
                    )
                ):
                    privacy_blocked_ids.append(hypothesis.hypothesis_id)
                    continue
                source_is_current = (
                    record.profile_id == normalized_profile_id
                    and source_fingerprint == hypothesis.source_fingerprint
                    and not _source_is_superseded_from_connection(
                        self.career_repository,
                        connection,
                        hypothesis.source_evidence_id,
                        hypothesis.profile_id,
                    )
                    and _status_value(record.status)
                    == CandidateEvidenceStatus.USER_CONFIRMED.value
                    and all(
                        _status_value(claim.status)
                        == CandidateEvidenceStatus.USER_CONFIRMED.value
                        for claim in claims
                    )
                )
                if not source_is_current:
                    stale_ids.append(hypothesis.hypothesis_id)
                    continue
                authorized.append(
                    {
                        "hypothesisId": hypothesis.hypothesis_id,
                        "opportunityId": hypothesis.opportunity_id,
                        "useScope": purpose,
                        "triggerKind": hypothesis.trigger_kind,
                        "triggerReference": hypothesis.trigger_reference,
                        "triggerTextHash": hypothesis.trigger_text_hash,
                        "positioningGuidance": hypothesis.hypothesis_text,
                        "positioningGuidanceIsCandidateFact": False,
                        "copySafeClaims": [
                            {
                                "claimId": claim.claim_id,
                                "evidenceId": record.evidence_id,
                                "statement": claim.statement,
                                "claimType": claim.claim_type,
                                "canonicalName": claim.canonical_name,
                                "skills": list(claim.skills),
                                "metrics": list(claim.metrics),
                            }
                            for claim in claims
                        ],
                        "confidence": hypothesis.confidence,
                        "sourceFingerprint": hypothesis.source_fingerprint,
                        "policy": (
                            "岗位化假设只能作为组织已确认事实的内部指引；"
                            "不得把假设本身复制成候选人经历。"
                        ),
                    }
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        fingerprint = semantic_fingerprint(
            {
                "opportunityId": normalized_opportunity_id,
                "purpose": purpose,
                "triggerKind": trigger_kind,
                "triggerReference": normalized_trigger_reference,
                "triggerTextHash": current_trigger_hash,
                "authorized": authorized,
                "staleIds": stale_ids,
                "contextMismatchIds": context_mismatch_ids,
                "permissionRevokedIds": permission_revoked_ids,
                "privacyBlockedIds": privacy_blocked_ids,
            }
        )
        return {
            "contractVersion": "candidate_contribution_hypotheses_v1",
            "opportunityId": normalized_opportunity_id,
            "purpose": purpose,
            "triggerKind": trigger_kind,
            "triggerReference": normalized_trigger_reference,
            "triggerTextHash": current_trigger_hash,
            "fingerprint": fingerprint,
            "authorizedHypotheses": authorized,
            "staleHypothesisIds": sorted(stale_ids),
            "contextMismatchHypothesisIds": sorted(context_mismatch_ids),
            "permissionRevokedHypothesisIds": sorted(permission_revoked_ids),
            "privacyBlockedHypothesisIds": sorted(privacy_blocked_ids),
            "externalWritePerformed": False,
        }

    def learning_workspace(
        self,
        opportunity_id: str,
        *,
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        hypotheses = self.repository.list(
            profile_id=profile_id,
            opportunity_id=opportunity_id,
        )
        hypothesis_ids = {item.hypothesis_id for item in hypotheses}
        tasks = [
            task
            for task in self.repository.list_tasks()
            if task.hypothesis_id in hypothesis_ids
        ]
        return {
            "contractVersion": "candidate_contribution_hypothesis_learning_v1",
            "opportunityId": opportunity_id,
            "hypotheses": [
                {
                    **hypothesis.to_dict(),
                    "hypothesisIsCandidateFact": False,
                    "allowedWhileUnconfirmed": ["learning", "memory_prompt"],
                }
                for hypothesis in hypotheses
            ],
            "learningTasks": [task.to_dict() for task in tasks],
            "completionPolicy": (
                "完成状态只能来自本人操作和本人提供的练习或核对证据。"
            ),
            "externalWritePerformed": False,
        }

    def audit(self, hypothesis_id: str) -> dict[str, Any]:
        hypothesis = self.repository.get(hypothesis_id)
        if hypothesis is None:
            raise ValueError("贡献假设不存在")
        return {
            "hypothesis": hypothesis.to_dict(),
            "events": self.repository.list_events(hypothesis_id),
            "learningTasks": [
                task.to_dict()
                for task in self.repository.list_tasks(hypothesis_id)
            ],
            "externalWritePerformed": False,
        }
