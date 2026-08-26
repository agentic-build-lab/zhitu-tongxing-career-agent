from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
from uuid import uuid4

from .career_models import (
    CandidatePreferences,
    candidate_preferences_fingerprint,
)
from .career_store import CareerRepository
from .opportunity_assessment_refresh import (
    CURRENT_OPPORTUNITY_STATUSES,
    OpportunityAssessmentRefreshService,
)


PUBLIC_PREFERENCE_FIELDS: dict[str, str] = {
    "targetRoles": "target_roles",
    "preferredCities": "preferred_cities",
    "preferredIndustries": "preferred_industries",
    "preferredWorkScenarios": "preferred_work_scenarios",
    "excludedIndustries": "excluded_industries",
    "preferredCompanyStages": "preferred_company_stages",
    "preferredEmploymentTypes": "preferred_employment_types",
    "preferredWorkModes": "preferred_work_modes",
    "acceptableWorkSchedules": "acceptable_work_schedules",
    "salaryFloorK": "salary_min_k",
    "salaryCeilingK": "salary_max_k",
    "salaryTargetMinK": "salary_target_min_k",
    "salaryTargetMaxK": "salary_target_max_k",
    "careerGoal": "career_goal",
    "personalConstraints": "personal_constraints",
}
INTERNAL_TO_PUBLIC_PREFERENCE_FIELDS = {
    internal_name: public_name
    for public_name, internal_name in PUBLIC_PREFERENCE_FIELDS.items()
}
LIST_PREFERENCE_FIELDS = frozenset(
    {
        "targetRoles",
        "preferredCities",
        "preferredIndustries",
        "preferredWorkScenarios",
        "excludedIndustries",
        "preferredCompanyStages",
        "preferredEmploymentTypes",
        "preferredWorkModes",
        "acceptableWorkSchedules",
    }
)
INTEGER_PREFERENCE_FIELDS = frozenset(
    {
        "salaryFloorK",
        "salaryCeilingK",
        "salaryTargetMinK",
        "salaryTargetMaxK",
    }
)
TEXT_PREFERENCE_FIELDS = frozenset({"careerGoal", "personalConstraints"})
PREFERENCE_SOURCES = frozenset(
    {
        "dashboard",
        "strategy",
        "ai_assistant",
        "history_undo",
        "local_api",
        "mcp",
        "candidate_profile_compat",
        "desktop_profile_form",
        "legacy_profile_cas",
        "schema_v12_migration",
    }
)
PREFERENCE_ACTORS = frozenset({"user", "other_ai", "codex", "system"})


class CandidatePreferenceConflictError(ValueError):
    def __init__(self, expected: str, current: str) -> None:
        self.expected_fingerprint = expected
        self.current_fingerprint = current
        super().__init__("偏好已变化，请刷新后重试")


class CandidatePreferenceDraftNotFoundError(ValueError):
    pass


class CandidatePreferenceDraftStateError(ValueError):
    pass


def _validate_fingerprint(value: str) -> str:
    normalized = value.strip().casefold()
    if not re.fullmatch(r"[0-9a-f]{64}", normalized):
        raise ValueError("expectedPreferenceFingerprint必须是64位SHA-256指纹")
    return normalized


def _normalize_source(value: str) -> str:
    normalized = value.strip() or "local_api"
    if normalized not in PREFERENCE_SOURCES:
        raise ValueError("偏好修改来源不在允许的本地来源白名单中")
    return normalized


def _normalize_actor(value: str) -> str:
    normalized = value.strip()
    if normalized not in PREFERENCE_ACTORS:
        raise ValueError("偏好操作者不在允许的服务端角色白名单中")
    return normalized


def _public_preferences(preferences: CandidatePreferences) -> dict[str, Any]:
    semantic = preferences.semantic_dict()
    return {
        public_name: semantic[internal_name]
        for public_name, internal_name in PUBLIC_PREFERENCE_FIELDS.items()
    }


def _public_preferences_from_internal(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        public_name: payload.get(internal_name)
        for public_name, internal_name in PUBLIC_PREFERENCE_FIELDS.items()
    }


def _internal_preferences_from_public(
    profile_id: str,
    payload: dict[str, Any],
) -> CandidatePreferences:
    return CandidatePreferences.from_dict(
        {
            "profile_id": profile_id,
            **{
                internal_name: payload[public_name]
                for public_name, internal_name in PUBLIC_PREFERENCE_FIELDS.items()
            },
        }
    )


class CandidatePreferenceService:
    """Versioned, audited preference proposals and explicitly authorized apply."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    @staticmethod
    def _normalized_patch(patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict) or not patch:
            raise ValueError("preferences patch不能为空")
        unknown_fields = sorted(set(patch) - set(PUBLIC_PREFERENCE_FIELDS))
        if unknown_fields:
            raise ValueError(
                "偏好补丁包含非白名单字段：" + "、".join(unknown_fields)
            )
        normalized: dict[str, Any] = {}
        for public_name, raw_value in patch.items():
            if public_name in LIST_PREFERENCE_FIELDS:
                if not isinstance(raw_value, list):
                    raise ValueError(f"{public_name}必须是字符串列表")
                values: list[str] = []
                for item in raw_value:
                    if not isinstance(item, str):
                        raise ValueError(f"{public_name}只能包含字符串")
                    value = item.strip()
                    if value and value not in values:
                        values.append(value)
                if len(values) > 50 or any(len(value) > 200 for value in values):
                    raise ValueError(f"{public_name}内容过多或过长")
                normalized[public_name] = values
            elif public_name in INTEGER_PREFERENCE_FIELDS:
                if type(raw_value) is not int or not 0 <= raw_value <= 200:
                    raise ValueError(f"{public_name}必须是0到200之间的整数")
                normalized[public_name] = raw_value
            elif public_name in TEXT_PREFERENCE_FIELDS:
                if not isinstance(raw_value, str):
                    raise ValueError(f"{public_name}必须是字符串")
                value = raw_value.strip()
                if len(value) > 2_000:
                    raise ValueError(f"{public_name}不能超过2000个字符")
                normalized[public_name] = value
        return normalized

    def _impact_preview(self) -> dict[str, Any]:
        opportunity_ids = [
            opportunity.opportunity_id
            for opportunity in self.repository.list_opportunities()
            if opportunity.status in CURRENT_OPPORTUNITY_STATUSES
            and opportunity.data_quality_state != "stale"
        ]
        return {
            "affectedJobCount": len(opportunity_ids),
            "reassessmentScope": "current_opportunities",
            "opportunityIds": opportunity_ids,
        }

    def _history_payload(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "historyId": row["history_id"],
            "version": row["version"],
            "previousVersion": row["previous_version"],
            "preferenceFingerprint": row["fingerprint"],
            "preferences": _public_preferences_from_internal(row["preferences"]),
            "actor": row["actor"],
            "source": row["source"],
            "action": row["action"],
            "draftId": row["draft_id"],
            "createdAt": row["created_at"],
        }

    @staticmethod
    def _preset_name(value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized or len(normalized) > 40:
            raise ValueError("偏好方案名称需要填写1到40个字符")
        return normalized

    @staticmethod
    def _preset_payload(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "presetId": row["preset_id"],
            "name": row["name"],
            "preferences": row["preferences"],
            "version": row["version"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def _validated_full_preset(
        self,
        profile_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if set(payload) != set(PUBLIC_PREFERENCE_FIELDS):
            raise ValueError("偏好方案必须包含完整的可编辑偏好字段")
        normalized = self._normalized_patch(payload)
        preferences = _internal_preferences_from_public(profile_id, normalized)
        return _public_preferences(preferences)

    def snapshot(
        self,
        profile_id: str = "primary",
        *,
        history_limit: int = 20,
    ) -> dict[str, Any]:
        normalized_id = profile_id.strip() or "primary"
        preferences = self.repository.load_candidate_preferences(normalized_id)
        history = [
            self._history_payload(row)
            for row in self.repository.list_candidate_preference_history(
                normalized_id,
                limit=history_limit,
            )
        ]
        latest_reassessment = next(
            (
                event
                for event in self.repository.list_candidate_preference_audit_events(
                    normalized_id,
                    limit=50,
                )
                if event["eventType"]
                in {
                    "preference_reassessment_pending",
                    "preference_reassessment_completed",
                }
            ),
            None,
        )
        reassessment_pending = bool(
            latest_reassessment
            and latest_reassessment["eventType"]
            == "preference_reassessment_pending"
        )
        return {
            "profileId": normalized_id,
            "version": preferences.version,
            "preferenceFingerprint": candidate_preferences_fingerprint(preferences),
            "factFingerprint": self.repository.candidate_facts_fingerprint(
                normalized_id,
                purpose="all",
            ),
            "preferences": _public_preferences(preferences),
            "actor": preferences.actor,
            "source": preferences.source,
            "updatedAt": preferences.updated_at,
            "history": history,
            "presets": [
                self._preset_payload(row)
                for row in self.repository.list_candidate_preference_presets(
                    normalized_id
                )
            ],
            "undo": {
                "available": preferences.version > 1,
                "targetVersion": preferences.version - 1 if preferences.version > 1 else 0,
            },
            "reassessment": {
                "pending": reassessment_pending,
                "retryAvailable": reassessment_pending,
                "lastAuditId": (
                    str(latest_reassessment["auditId"])
                    if latest_reassessment
                    else ""
                ),
            },
        }

    def create_preset(
        self,
        *,
        name: str,
        preferences: dict[str, Any],
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        normalized_id = profile_id.strip() or "primary"
        timestamp = datetime.now(timezone.utc).isoformat()
        row = self.repository.create_candidate_preference_preset(
            preset_id=f"preference_preset_{uuid4().hex}",
            profile_id=normalized_id,
            name=self._preset_name(name),
            preferences=self._validated_full_preset(
                normalized_id,
                preferences,
            ),
            created_at=timestamp,
        )
        return self._preset_payload(row)

    def update_preset(
        self,
        preset_id: str,
        *,
        expected_version: int,
        name: str | None = None,
        preferences: dict[str, Any] | None = None,
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        normalized_id = profile_id.strip() or "primary"
        normalized_name = self._preset_name(name) if name is not None else None
        normalized_preferences = (
            self._validated_full_preset(normalized_id, preferences)
            if preferences is not None
            else None
        )
        if normalized_name is None and normalized_preferences is None:
            raise ValueError("偏好方案没有需要更新的内容")
        row = self.repository.update_candidate_preference_preset(
            preset_id,
            profile_id=normalized_id,
            expected_version=expected_version,
            name=normalized_name,
            preferences=normalized_preferences,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        if row is None:
            raise KeyError("偏好方案不存在")
        return self._preset_payload(row)

    def delete_preset(
        self,
        preset_id: str,
        *,
        expected_version: int,
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        normalized_id = profile_id.strip() or "primary"
        deleted = self.repository.delete_candidate_preference_preset(
            preset_id,
            profile_id=normalized_id,
            expected_version=expected_version,
        )
        if not deleted:
            raise KeyError("偏好方案不存在或已变化")
        return {"deleted": True, "presetId": preset_id}

    def create_draft(
        self,
        *,
        expected_preference_fingerprint: str,
        patch: dict[str, Any] | None = None,
        profile_id: str = "primary",
        actor: str,
        source: str,
        undo_previous_version: bool = False,
    ) -> dict[str, Any]:
        normalized_id = profile_id.strip() or "primary"
        expected = _validate_fingerprint(expected_preference_fingerprint)
        current = self.repository.load_candidate_preferences(normalized_id)
        current_fingerprint = candidate_preferences_fingerprint(current)
        if expected != current_fingerprint:
            raise CandidatePreferenceConflictError(expected, current_fingerprint)
        if undo_previous_version and patch:
            raise ValueError("撤销上一版时不能同时提交偏好补丁")
        before_public = _public_preferences(current)
        if undo_previous_version:
            if current.version <= 1:
                raise CandidatePreferenceDraftStateError("当前没有可撤销的上一版偏好")
            previous = self.repository.get_candidate_preference_history_version(
                normalized_id,
                current.version - 1,
            )
            if previous is None:
                raise CandidatePreferenceDraftStateError("上一版偏好历史不存在")
            after_public = _public_preferences_from_internal(previous["preferences"])
            normalized_patch = {
                field_name: after_public[field_name]
                for field_name in PUBLIC_PREFERENCE_FIELDS
                if before_public[field_name] != after_public[field_name]
            }
            action = "undo"
            normalized_source = "history_undo"
        else:
            normalized_patch = self._normalized_patch(patch or {})
            after_public = {**before_public, **normalized_patch}
            action = "patch"
            normalized_source = _normalize_source(source)
        after = _internal_preferences_from_public(normalized_id, after_public)
        after_public = _public_preferences(after)
        diff = [
            {
                "field": field_name,
                "before": before_public[field_name],
                "after": after_public[field_name],
            }
            for field_name in PUBLIC_PREFERENCE_FIELDS
            if before_public[field_name] != after_public[field_name]
        ]
        if not diff:
            raise CandidatePreferenceDraftStateError("偏好补丁没有产生任何变化")
        timestamp = datetime.now(timezone.utc).isoformat()
        record = {
            "draft_id": f"preference_draft_{uuid4().hex}",
            "profile_id": normalized_id,
            "base_fingerprint": current_fingerprint,
            "patch": normalized_patch,
            "before_preferences": current.semantic_dict(),
            "after_preferences": after.semantic_dict(),
            "diff": diff,
            "impact": self._impact_preview(),
            "actor": _normalize_actor(actor),
            "source": normalized_source,
            "action": action,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        created, observed_fingerprint = (
            self.repository.create_candidate_preference_draft_if_current(record)
        )
        if not created:
            raise CandidatePreferenceConflictError(expected, observed_fingerprint)
        return self.get_draft(record["draft_id"])

    def _draft_payload(self, row: dict[str, Any]) -> dict[str, Any]:
        current = self.repository.load_candidate_preferences(row["profile_id"])
        authorization = dict(row["authorization"])
        after = CandidatePreferences.from_dict(
            {
                **row["after_preferences"],
                "profile_id": row["profile_id"],
            }
        )
        return {
            "draftId": row["draft_id"],
            "profileId": row["profile_id"],
            "status": row["status"],
            "action": row["action"],
            "basePreferenceFingerprint": row["base_fingerprint"],
            "patch": row["patch"],
            "beforePreferences": _public_preferences_from_internal(
                row["before_preferences"]
            ),
            "afterPreferences": _public_preferences(after),
            "afterPreferenceFingerprint": candidate_preferences_fingerprint(after),
            "diff": row["diff"],
            "impact": row["impact"],
            "actor": row["actor"],
            "source": row["source"],
            "authorization": {
                "required": True,
                "granted": bool(authorization.get("granted", False)),
                "authorizedBy": str(authorization.get("authorizedBy", "")),
                "note": str(authorization.get("note", "")),
                "authorizedAt": str(authorization.get("authorizedAt", "")),
            },
            "appliedVersion": row["applied_version"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
            "canApply": (
                row["status"] == "draft"
                and row["base_fingerprint"]
                == candidate_preferences_fingerprint(current)
            ),
        }

    def get_draft(self, draft_id: str) -> dict[str, Any]:
        row = self.repository.get_candidate_preference_draft(draft_id)
        if row is None:
            raise CandidatePreferenceDraftNotFoundError("偏好草稿不存在")
        return self._draft_payload(row)

    def apply_draft(
        self,
        draft_id: str,
        *,
        expected_preference_fingerprint: str,
        actor: str,
        source: str,
        confirmed: bool,
        authorization_note: str = "",
    ) -> dict[str, Any]:
        if not confirmed:
            raise PermissionError("应用偏好草稿需要明确的本地授权")
        expected = _validate_fingerprint(expected_preference_fingerprint)
        normalized_actor = _normalize_actor(actor)
        normalized_source = _normalize_source(source)
        note = authorization_note.strip()
        if len(note) > 1_000:
            raise ValueError("偏好授权说明不能超过1000个字符")
        if normalized_actor == "codex" and not note:
            raise PermissionError("Codex应用偏好草稿必须记录用户授权说明")
        authorized_at = datetime.now(timezone.utc).isoformat()
        authorization = {
            "granted": True,
            "authorizedBy": "user",
            "note": note,
            "authorizedAt": authorized_at,
        }
        result = self.repository.apply_candidate_preference_draft_if_current(
            draft_id,
            expected_fingerprint=expected,
            actor=normalized_actor,
            source=normalized_source,
            authorization=authorization,
        )
        if result["state"] == "not_found":
            raise CandidatePreferenceDraftNotFoundError("偏好草稿不存在")
        if result["state"] == "conflict":
            raise CandidatePreferenceConflictError(
                expected,
                str(result["current_fingerprint"]),
            )
        if result["state"] != "applied":
            raise CandidatePreferenceDraftStateError("偏好草稿当前不可应用")
        if result.get("fact_payload_unchanged") is not True:
            raise RuntimeError("偏好应用意外改变了候选人事实指纹")
        error_present = False
        try:
            raw_refresh = OpportunityAssessmentRefreshService(
                self.repository
            ).refresh_current()
            assessment_refresh = {
                **raw_refresh,
                "errors": [
                    {
                        "opportunityId": str(item.get("opportunityId", "")),
                        "error": "reassessment_failed",
                    }
                    for item in raw_refresh.get("errors", [])
                ],
            }
            error_present = int(assessment_refresh.get("failedCount", 0)) > 0
        except Exception:
            error_present = True
            assessment_refresh = {
                "refreshedCount": 0,
                "failedCount": 1,
                "assessments": [],
                "errors": [{"opportunityId": "", "error": "reassessment_failed"}],
            }
        reassessment_pending = error_present
        self.repository.record_candidate_preference_audit_event(
            profile_id=str(result["draft"]["profile_id"]),
            draft_id=str(result["draft"]["draft_id"]),
            actor=normalized_actor,
            source=normalized_source,
            event_type=(
                "preference_reassessment_pending"
                if reassessment_pending
                else "preference_reassessment_completed"
            ),
            details={
                "refreshedCount": int(
                    assessment_refresh.get("refreshedCount", 0)
                ),
                "failedCount": int(assessment_refresh.get("failedCount", 0)),
            },
        )
        return {
            "applied": True,
            "preferences": self.snapshot(str(result["draft"]["profile_id"])),
            "draft": self._draft_payload(result["draft"]),
            "assessmentRefresh": assessment_refresh,
            "reassessmentPending": reassessment_pending,
            "errorPresent": error_present,
            "audit": result["audit"],
        }

    def retry_reassessment(
        self,
        *,
        profile_id: str = "primary",
        actor: str = "user",
        source: str = "local_api",
    ) -> dict[str, Any]:
        normalized_actor = _normalize_actor(actor)
        normalized_source = _normalize_source(source)
        try:
            raw_refresh = OpportunityAssessmentRefreshService(
                self.repository
            ).refresh_current()
            refresh = {
                **raw_refresh,
                "errors": [
                    {
                        "opportunityId": str(item.get("opportunityId", "")),
                        "error": "reassessment_failed",
                    }
                    for item in raw_refresh.get("errors", [])
                ],
            }
            pending = int(refresh.get("failedCount", 0)) > 0
        except Exception:
            pending = True
            refresh = {
                "refreshedCount": 0,
                "failedCount": 1,
                "assessments": [],
                "errors": [{"opportunityId": "", "error": "reassessment_failed"}],
            }
        audit = self.repository.record_candidate_preference_audit_event(
            profile_id=profile_id,
            draft_id="",
            actor=normalized_actor,
            source=normalized_source,
            event_type=(
                "preference_reassessment_pending"
                if pending
                else "preference_reassessment_completed"
            ),
            details={
                "refreshedCount": int(refresh.get("refreshedCount", 0)),
                "failedCount": int(refresh.get("failedCount", 0)),
            },
        )
        return {
            "assessmentRefresh": refresh,
            "reassessmentPending": pending,
            "errorPresent": pending,
            "audit": audit,
        }

    def undo_previous(
        self,
        *,
        expected_preference_fingerprint: str,
        profile_id: str = "primary",
        actor: str = "user",
        source: str = "history_undo",
        confirmed: bool,
        authorization_note: str = "",
    ) -> dict[str, Any]:
        draft = self.create_draft(
            expected_preference_fingerprint=expected_preference_fingerprint,
            profile_id=profile_id,
            actor=actor,
            source="history_undo",
            undo_previous_version=True,
        )
        return self.apply_draft(
            str(draft["draftId"]),
            expected_preference_fingerprint=expected_preference_fingerprint,
            actor=actor,
            source=source,
            confirmed=confirmed,
            authorization_note=authorization_note,
        )
