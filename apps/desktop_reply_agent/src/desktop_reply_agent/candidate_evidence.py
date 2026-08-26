from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Iterable
from uuid import uuid4

from .career_models import (
    CANDIDATE_CLAIM_TYPES,
    CANDIDATE_CLAIM_USE_SCOPES,
    CANDIDATE_EVIDENCE_SOURCE_KINDS,
    CANDIDATE_EVIDENCE_TYPES,
    CandidateClaim,
    CandidateEvidenceRecord,
    CandidateEvidenceStatus,
    CandidateProfile,
)
from .career_store import CareerRepository


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_list(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(value.strip() for value in values if value.strip()))


def _chunks(text: str, maximum: int = 2000) -> list[str]:
    paragraphs = [item.strip() for item in text.splitlines() if item.strip()]
    chunks: list[str] = []
    for paragraph in paragraphs or ([text.strip()] if text.strip() else []):
        remaining = paragraph
        while remaining:
            chunks.append(remaining[:maximum])
            remaining = remaining[maximum:]
    return chunks


class CandidateEvidenceService:
    """Manage candidate facts without silently promoting imported content.

    All create and update paths persist drafts. Only ``confirm`` can make a
    record and its atomic claims available to career analysis or job artifacts.
    """

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    @staticmethod
    def _claim_from_input(
        value: CandidateClaim | dict[str, Any],
        *,
        evidence_id: str,
        now: str,
        existing_claims: dict[str, CandidateClaim] | None = None,
    ) -> CandidateClaim:
        if isinstance(value, CandidateClaim):
            payload = value.to_dict()
        elif isinstance(value, dict):
            payload = dict(value)
        else:
            raise ValueError("候选人声明必须是CandidateClaim或字典")
        claim_id = str(payload.get("claim_id", payload.get("claimId", ""))).strip()
        claim_id = claim_id or f"candidate_claim_{uuid4().hex}"
        existing = (existing_claims or {}).get(claim_id)
        claim_type = str(
            payload.get("claim_type", payload.get("claimType", "other"))
        ).strip()
        if claim_type not in CANDIDATE_CLAIM_TYPES:
            raise ValueError("候选人声明类型无效")
        statement = str(payload.get("statement", "")).strip()
        scopes_value = payload.get("use_scopes", payload.get("useScopes", ["analysis"]))
        if not isinstance(scopes_value, list):
            raise ValueError("候选人声明使用范围必须是列表")
        scopes = _clean_list(str(item) for item in scopes_value)
        if any(scope not in CANDIDATE_CLAIM_USE_SCOPES for scope in scopes):
            raise ValueError("候选人声明使用范围无效")
        if "analysis" not in scopes:
            scopes.insert(0, "analysis")

        def list_value(snake_name: str, camel_name: str) -> list[str]:
            raw = payload.get(snake_name, payload.get(camel_name, []))
            if not isinstance(raw, list):
                raise ValueError(f"{snake_name}必须是列表")
            return _clean_list(str(item) for item in raw)

        claim = CandidateClaim(
            claim_id=claim_id,
            evidence_id=evidence_id,
            claim_type=claim_type,
            statement=statement,
            canonical_name=str(
                payload.get("canonical_name", payload.get("canonicalName", ""))
            ).strip(),
            skills=list_value("skills", "skills"),
            tags=list_value("tags", "tags"),
            metrics=list_value("metrics", "metrics"),
            source_reference=str(
                payload.get("source_reference", payload.get("sourceRef", ""))
            ).strip(),
            use_scopes=scopes,
            status=CandidateEvidenceStatus.DRAFT,
            version=(existing.version + 1 if existing else 1),
            created_at=(existing.created_at if existing else now),
            updated_at=now,
        )
        claim.validate()
        return claim

    def create_draft(
        self,
        *,
        evidence_type: str,
        title: str,
        claims: list[CandidateClaim | dict[str, Any]],
        evidence_id: str = "",
        profile_id: str = "primary",
        objective: str = "",
        responsibilities: Iterable[str] = (),
        technical_stack: Iterable[str] = (),
        challenges: Iterable[str] = (),
        actions: Iterable[str] = (),
        verifiable_results: Iterable[str] = (),
        retrospective: str = "",
        source_references: Iterable[str] = (),
        source_kind: str = "manual",
        supersedes_evidence_id: str = "",
    ) -> dict[str, Any]:
        if evidence_type not in CANDIDATE_EVIDENCE_TYPES:
            raise ValueError("候选人证据类型无效")
        if source_kind not in CANDIDATE_EVIDENCE_SOURCE_KINDS:
            raise ValueError("候选人证据来源类型无效")
        now = _utc_now()
        normalized_evidence_id = evidence_id.strip()
        evidence_id = normalized_evidence_id or f"candidate_evidence_{uuid4().hex}"
        record = CandidateEvidenceRecord(
            evidence_id=evidence_id,
            profile_id=profile_id.strip() or "primary",
            evidence_type=evidence_type,
            title=title.strip(),
            objective=objective.strip(),
            responsibilities=_clean_list(responsibilities),
            technical_stack=_clean_list(technical_stack),
            challenges=_clean_list(challenges),
            actions=_clean_list(actions),
            verifiable_results=_clean_list(verifiable_results),
            retrospective=retrospective.strip(),
            source_references=_clean_list(source_references),
            source_kind=source_kind,
            status=CandidateEvidenceStatus.DRAFT,
            supersedes_evidence_id=supersedes_evidence_id.strip(),
            created_at=now,
            updated_at=now,
        )
        built_claims = [
            self._claim_from_input(item, evidence_id=evidence_id, now=now)
            for item in claims
        ]
        self.repository.create_candidate_evidence_draft(record, built_claims)
        return self._aggregate_payload(record, built_claims)

    def get(self, evidence_id: str) -> dict[str, Any]:
        record = self.repository.get_candidate_evidence_record(evidence_id)
        if record is None:
            raise ValueError("候选人证据不存在")
        return self._aggregate_payload(
            record,
            self.repository.list_candidate_claims(record.evidence_id),
        )

    def list(
        self,
        *,
        profile_id: str = "primary",
        status: str = "",
    ) -> list[dict[str, Any]]:
        return [
            self._aggregate_payload(
                record,
                self.repository.list_candidate_claims(record.evidence_id),
            )
            for record in self.repository.list_candidate_evidence_records(
                profile_id=profile_id,
                status=status,
            )
        ]

    def update(
        self,
        evidence_id: str,
        *,
        expected_version: int,
        claims: list[CandidateClaim | dict[str, Any]] | None = None,
        evidence_type: str | None = None,
        title: str | None = None,
        objective: str | None = None,
        responsibilities: Iterable[str] | None = None,
        technical_stack: Iterable[str] | None = None,
        challenges: Iterable[str] | None = None,
        actions: Iterable[str] | None = None,
        verifiable_results: Iterable[str] | None = None,
        retrospective: str | None = None,
        source_references: Iterable[str] | None = None,
        supersedes_evidence_id: str | None = None,
    ) -> dict[str, Any]:
        current = self.repository.get_candidate_evidence_record(evidence_id)
        if current is None:
            raise ValueError("候选人证据不存在")
        if current.version != expected_version:
            raise RuntimeError("候选人证据已被其他操作更新，请刷新后重试")
        old_claim_list = self.repository.list_candidate_claims(current.evidence_id)
        old_claims = {claim.claim_id: claim for claim in old_claim_list}
        now = _utc_now()
        updated_record = replace(
            current,
            evidence_type=(evidence_type if evidence_type is not None else current.evidence_type),
            title=(title.strip() if title is not None else current.title),
            objective=(objective.strip() if objective is not None else current.objective),
            responsibilities=(
                _clean_list(responsibilities)
                if responsibilities is not None
                else current.responsibilities
            ),
            technical_stack=(
                _clean_list(technical_stack)
                if technical_stack is not None
                else current.technical_stack
            ),
            challenges=(
                _clean_list(challenges) if challenges is not None else current.challenges
            ),
            actions=_clean_list(actions) if actions is not None else current.actions,
            verifiable_results=(
                _clean_list(verifiable_results)
                if verifiable_results is not None
                else current.verifiable_results
            ),
            retrospective=(
                retrospective.strip()
                if retrospective is not None
                else current.retrospective
            ),
            source_references=(
                _clean_list(source_references)
                if source_references is not None
                else current.source_references
            ),
            supersedes_evidence_id=(
                supersedes_evidence_id.strip()
                if supersedes_evidence_id is not None
                else current.supersedes_evidence_id
            ),
            status=CandidateEvidenceStatus.DRAFT,
            rejection_reason="",
            version=current.version + 1,
            updated_at=now,
            confirmed_at="",
            rejected_at="",
        )
        claim_inputs: list[CandidateClaim | dict[str, Any]] = (
            list(claims) if claims is not None else old_claim_list
        )
        updated_claims = [
            self._claim_from_input(
                item,
                evidence_id=current.evidence_id,
                now=now,
                existing_claims=old_claims,
            )
            for item in claim_inputs
        ]
        self.repository.update_candidate_evidence_draft(
            updated_record,
            updated_claims,
            expected_version=expected_version,
        )
        return self._aggregate_payload(updated_record, updated_claims)

    def confirm(
        self,
        evidence_id: str,
        *,
        expected_version: int,
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor.strip().casefold() != "user":
            raise PermissionError("只有用户可以确认候选人能力证据")
        record, claims = self.repository.confirm_candidate_evidence(
            evidence_id,
            expected_version=expected_version,
            actor=actor,
        )
        return self._aggregate_payload(record, claims)

    def reject(
        self,
        evidence_id: str,
        *,
        expected_version: int,
        reason: str,
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor.strip().casefold() != "user":
            raise PermissionError("只有用户可以拒绝候选人能力证据")
        record, claims = self.repository.reject_candidate_evidence(
            evidence_id,
            expected_version=expected_version,
            reason=reason,
        )
        return self._aggregate_payload(record, claims)

    def delete(self, evidence_id: str, *, expected_version: int) -> bool:
        return self.repository.delete_candidate_evidence(
            evidence_id,
            expected_version=expected_version,
        )

    def confirmed_snapshot(
        self,
        profile_id: str = "primary",
        *,
        purpose: str = "analysis",
    ) -> dict[str, Any]:
        aggregates = self.repository.confirmed_candidate_evidence_aggregates(
            profile_id,
            purpose=purpose,
        )
        claim_payloads: list[dict[str, Any]] = []
        summary_sections: list[str] = []
        include_internal_details = purpose in {"analysis", "all"}
        for record, claims in aggregates:
            statements: list[str] = []
            for claim in claims:
                claim_technical_stack = list(record.technical_stack)
                if not include_internal_details:
                    explicitly_bound_skills = {
                        value.strip().casefold()
                        for value in [*claim.skills, claim.canonical_name]
                        if value.strip()
                    }
                    claim_technical_stack = [
                        value
                        for value in record.technical_stack
                        if value.strip().casefold() in explicitly_bound_skills
                    ]
                statements.append(f"- {claim.statement.strip()}")
                claim_payloads.append(
                    {
                        "claimId": claim.claim_id,
                        "evidenceId": record.evidence_id,
                        "evidenceType": record.evidence_type,
                        "claimType": claim.claim_type,
                        "title": record.title,
                        "statement": claim.statement,
                        "canonicalName": claim.canonical_name,
                        "skills": list(claim.skills),
                        "technicalStack": claim_technical_stack,
                        "tags": list(claim.tags),
                        "metrics": list(claim.metrics),
                        "sourceRef": (
                            claim.source_reference if include_internal_details else ""
                        ),
                        "useScopes": list(claim.use_scopes),
                    }
                )
            detail_lines: list[str] = []
            if include_internal_details:
                if record.objective:
                    detail_lines.append(f"目标：{record.objective}")
                if record.responsibilities:
                    detail_lines.append("本人职责：" + "；".join(record.responsibilities))
                if record.technical_stack:
                    detail_lines.append("技术栈：" + "、".join(record.technical_stack))
                if record.challenges:
                    detail_lines.append("难点：" + "；".join(record.challenges))
                if record.actions:
                    detail_lines.append("行动：" + "；".join(record.actions))
                if record.verifiable_results:
                    detail_lines.append(
                        "可验证结果：" + "；".join(record.verifiable_results)
                    )
                if record.retrospective:
                    detail_lines.append(f"复盘：{record.retrospective}")
            summary_sections.append(
                "\n".join(
                    [f"### {record.title}（{record.evidence_type}）", *detail_lines, *statements]
                )
            )
        claim_payloads.sort(
            key=lambda item: (
                str(item["evidenceType"]),
                str(item["title"]).casefold(),
                str(item["claimType"]),
                str(item["statement"]),
                str(item["claimId"]),
            )
        )
        return {
            "profileId": profile_id,
            "purpose": purpose,
            "fingerprint": self.repository.confirmed_candidate_evidence_fingerprint(
                profile_id,
                purpose=purpose,
            ),
            "summaryMarkdown": "\n\n".join(summary_sections),
            "evidenceCount": len(aggregates),
            "claimCount": len(claim_payloads),
            "claims": claim_payloads,
        }

    def suggest_from_profile(
        self,
        profile_id: str = "primary",
    ) -> list[dict[str, Any]]:
        """Return unsaved draft suggestions from legacy CandidateProfile fields."""

        return [
            {**self._aggregate_payload(record, claims), "saved": False}
            for record, claims in self._profile_suggestion_aggregates(
                self.repository.load_profile(profile_id)
            )
        ]

    def import_profile_drafts(
        self,
        profile_id: str = "primary",
    ) -> list[dict[str, Any]]:
        """Explicitly persist profile-derived suggestions, always as drafts."""

        imported: list[dict[str, Any]] = []
        for record, claims in self._profile_suggestion_aggregates(
            self.repository.load_profile(profile_id)
        ):
            self.repository.create_candidate_evidence_draft(record, claims)
            imported.append(self._aggregate_payload(record, claims))
        return imported

    def _profile_suggestion_aggregates(
        self,
        profile: CandidateProfile,
    ) -> list[tuple[CandidateEvidenceRecord, list[CandidateClaim]]]:
        now = _utc_now()
        links = _clean_list(profile.links.splitlines())
        suggestions: list[tuple[CandidateEvidenceRecord, list[dict[str, Any]]]] = []
        education_statement = "；".join(
            item
            for item in (
                f"学历：{profile.education}" if profile.education else "",
                f"专业：{profile.major}" if profile.major else "",
                f"毕业时间：{profile.graduation_year}" if profile.graduation_year else "",
            )
            if item
        )
        if education_statement:
            suggestions.append(
                (
                    CandidateEvidenceRecord(
                        evidence_id=f"candidate_evidence_{uuid4().hex}",
                        profile_id=profile.profile_id,
                        evidence_type="education",
                        title="教育背景（待确认）",
                        objective=education_statement,
                        source_kind="profile_import",
                        created_at=now,
                        updated_at=now,
                    ),
                    [
                        {
                            "claim_type": "education",
                            "statement": education_statement,
                            "tags": [profile.major] if profile.major else [],
                        }
                    ],
                )
            )
        if profile.skills:
            suggestions.append(
                (
                    CandidateEvidenceRecord(
                        evidence_id=f"candidate_evidence_{uuid4().hex}",
                        profile_id=profile.profile_id,
                        evidence_type="skill",
                        title="技能清单（待确认）",
                        technical_stack=list(profile.skills),
                        source_kind="profile_import",
                        created_at=now,
                        updated_at=now,
                    ),
                    [
                        {
                            "claim_type": "skill",
                            "statement": f"具备{skill}相关能力",
                            "canonical_name": skill,
                            "skills": [skill],
                        }
                        for skill in profile.skills
                    ],
                )
            )
        for evidence_type, title, text, claim_type in (
            ("project", "项目经历（待确认）", profile.projects, "experience"),
            ("work", "工作经历（待确认）", profile.work_experience, "experience"),
            ("certificate", "证书与荣誉（待确认）", profile.certificates, "certificate"),
            ("other", "能力摘要（待确认）", profile.capability_summary, "other"),
        ):
            statements = _chunks(text)
            if not statements:
                continue
            record_kwargs: dict[str, Any] = {
                "evidence_id": f"candidate_evidence_{uuid4().hex}",
                "profile_id": profile.profile_id,
                "evidence_type": evidence_type,
                "title": title,
                "objective": statements[0],
                "source_kind": "profile_import",
                "created_at": now,
                "updated_at": now,
            }
            if evidence_type == "project":
                record_kwargs["source_references"] = links
            elif evidence_type == "work":
                record_kwargs["responsibilities"] = statements
            suggestions.append(
                (
                    CandidateEvidenceRecord(**record_kwargs),
                    [
                        {"claim_type": claim_type, "statement": statement}
                        for statement in statements
                    ],
                )
            )
        aggregates: list[tuple[CandidateEvidenceRecord, list[CandidateClaim]]] = []
        for record, claim_inputs in suggestions:
            record.validate()
            claims = [
                self._claim_from_input(
                    item,
                    evidence_id=record.evidence_id,
                    now=now,
                )
                for item in claim_inputs
            ]
            aggregates.append((record, claims))
        return aggregates

    @staticmethod
    def _aggregate_payload(
        record: CandidateEvidenceRecord,
        claims: list[CandidateClaim],
    ) -> dict[str, Any]:
        return {
            "record": record.to_dict(),
            "claims": [claim.to_dict() for claim in claims],
        }
