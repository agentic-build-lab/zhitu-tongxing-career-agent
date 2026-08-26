from __future__ import annotations

from datetime import datetime, timezone
import json
import sqlite3
from typing import Any
from uuid import uuid4

from .candidate_location_models import (
    AuthorizationStatus,
    CandidateLocationAnchor,
    CommuteAssessment,
    CommutePreference,
    LOCATION_CONTRACT_VERSION,
    LOCATION_PRECISION_RANK,
    LocationStorageAuthorization,
    OpportunityLocation,
    PreferredRegion,
    PrivateCandidateLocation,
    RecruitmentProcessPreference,
    RouteAuthorization,
    semantic_fingerprint,
    utc_now_iso,
)
from .career_store import CareerRepository
from .career_models import JobOpportunity


def _json_dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_load(value: str) -> dict[str, Any]:
    payload = json.loads(value)
    if not isinstance(payload, dict):
        raise RuntimeError("候选人位置数据不是JSON对象")
    return payload


class CandidateLocationVersionConflictError(ValueError):
    def __init__(self, expected_version: int, current_version: int) -> None:
        self.expected_version = expected_version
        self.current_version = current_version
        super().__init__(
            f"位置偏好版本冲突：expected={expected_version}, current={current_version}"
        )


class CandidateLocationConflictError(ValueError):
    def __init__(self, domain: str, expected: str, current: str) -> None:
        self.domain = domain
        self.expected_fingerprint = expected
        self.current_fingerprint = current
        super().__init__(f"{domain}指纹冲突")


class CandidateLocationAuthorizationError(PermissionError):
    pass


class CandidateLocationRepository:
    """Typed v13 storage with a hard boundary around private candidate values."""

    def __init__(self, career_repository: CareerRepository) -> None:
        self.career_repository = career_repository

    @staticmethod
    def _next_version(
        connection: sqlite3.Connection,
        *,
        table_name: str,
        key_column: str,
        key_value: str,
        expected_version: int | None,
    ) -> int:
        row = connection.execute(
            f"SELECT version FROM {table_name} "
            f"WHERE {key_column} = ? AND is_current = 1",
            (key_value,),
        ).fetchone()
        current_version = int(row["version"]) if row is not None else 0
        if expected_version is not None and expected_version != current_version:
            raise CandidateLocationVersionConflictError(
                expected_version,
                current_version,
            )
        return current_version + 1

    @staticmethod
    def _assert_fingerprint(
        *,
        domain: str,
        expected_fingerprint: str | None,
        current_fingerprint: str,
    ) -> None:
        if (
            expected_fingerprint is not None
            and expected_fingerprint != current_fingerprint
        ):
            raise CandidateLocationConflictError(
                domain,
                expected_fingerprint,
                current_fingerprint,
            )

    @staticmethod
    def _current_single_fingerprint(
        connection: sqlite3.Connection,
        *,
        table_name: str,
        key_column: str,
        key_value: str,
    ) -> str:
        row = connection.execute(
            f"SELECT fingerprint FROM {table_name} "
            f"WHERE {key_column} = ? AND is_current = 1",
            (key_value,),
        ).fetchone()
        return str(row["fingerprint"]) if row is not None else ""

    @staticmethod
    def _current_collection_fingerprint(
        connection: sqlite3.Connection,
        *,
        table_name: str,
        id_column: str,
        profile_id: str,
    ) -> str:
        rows = connection.execute(
            f"SELECT payload_json FROM {table_name} "
            f"WHERE profile_id = ? AND is_current = 1 ORDER BY {id_column}",
            (profile_id,),
        ).fetchall()
        return semantic_fingerprint([_json_load(row["payload_json"]) for row in rows])

    @staticmethod
    def _record_audit(
        connection: sqlite3.Connection,
        *,
        profile_id: str,
        event_type: str,
        authorization_id: str = "",
        anchor_id: str = "",
        precision: str = "",
        provider_name: str = "",
        purpose: str = "",
        details: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        created_at = timestamp or utc_now_iso()
        audit_id = f"location_audit_{uuid4().hex}"
        safe_details = details or {}
        forbidden_fragments = (
            "address",
            "station",
            "landmark",
            "latitude",
            "longitude",
            "coordinate",
            "privatelocation",
            "private_location",
        )

        def has_private_key(value: Any) -> bool:
            if isinstance(value, dict):
                return any(
                    any(
                        fragment in str(key).casefold()
                        for fragment in forbidden_fragments
                    )
                    or has_private_key(item)
                    for key, item in value.items()
                )
            if isinstance(value, (list, tuple)):
                return any(has_private_key(item) for item in value)
            return False

        if has_private_key(safe_details):
            raise ValueError("位置隐私审计不得包含地址或坐标")
        connection.execute(
            """
            INSERT INTO location_privacy_audit_events(
                audit_id, profile_id, event_type, authorization_id,
                anchor_id, precision, provider_name, purpose,
                payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                profile_id,
                event_type,
                authorization_id,
                anchor_id,
                precision,
                provider_name,
                purpose,
                _json_dump(safe_details),
                created_at,
            ),
        )
        return {
            "auditId": audit_id,
            "profileId": profile_id,
            "eventType": event_type,
            "authorizationId": authorization_id,
            "anchorId": anchor_id,
            "precision": precision,
            "providerName": provider_name,
            "purpose": purpose,
            "details": safe_details,
            "createdAt": created_at,
        }

    def save_recruitment_process_preference(
        self,
        preference: RecruitmentProcessPreference,
        *,
        expected_version: int | None = None,
        expected_fingerprint: str | None = None,
    ) -> RecruitmentProcessPreference:
        preference.validate()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_fingerprint = self._current_single_fingerprint(
                connection,
                table_name="recruitment_process_preferences",
                key_column="profile_id",
                key_value=preference.profile_id,
            )
            self._assert_fingerprint(
                domain="recruitment_process_preference",
                expected_fingerprint=expected_fingerprint,
                current_fingerprint=current_fingerprint,
            )
            version = self._next_version(
                connection,
                table_name="recruitment_process_preferences",
                key_column="profile_id",
                key_value=preference.profile_id,
                expected_version=expected_version,
            )
            timestamp = utc_now_iso()
            connection.execute(
                """
                UPDATE recruitment_process_preferences
                SET is_current = 0
                WHERE profile_id = ? AND is_current = 1
                """,
                (preference.profile_id,),
            )
            connection.execute(
                """
                INSERT INTO recruitment_process_preferences(
                    profile_id, version, is_current, payload_json,
                    fingerprint, actor, source, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?, ?)
                """,
                (
                    preference.profile_id,
                    version,
                    _json_dump(preference.semantic_dict()),
                    preference.fingerprint(),
                    preference.actor,
                    preference.source,
                    timestamp,
                ),
            )
        return self.get_recruitment_process_preference(preference.profile_id)  # type: ignore[return-value]

    def get_recruitment_process_preference(
        self,
        profile_id: str = "primary",
    ) -> RecruitmentProcessPreference | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM recruitment_process_preferences
                WHERE profile_id = ? AND is_current = 1
                """,
                (profile_id.strip() or "primary",),
            ).fetchone()
        if row is None:
            return None
        return RecruitmentProcessPreference.from_dict(
            {
                **_json_load(row["payload_json"]),
                "profile_id": row["profile_id"],
                "version": row["version"],
                "actor": row["actor"],
                "source": row["source"],
                "created_at": row["created_at"],
            }
        )

    def save_commute_preference(
        self,
        preference: CommutePreference,
        *,
        expected_version: int | None = None,
        expected_fingerprint: str | None = None,
    ) -> CommutePreference:
        preference.validate()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_fingerprint = self._current_single_fingerprint(
                connection,
                table_name="commute_preferences",
                key_column="profile_id",
                key_value=preference.profile_id,
            )
            self._assert_fingerprint(
                domain="commute_preference",
                expected_fingerprint=expected_fingerprint,
                current_fingerprint=current_fingerprint,
            )
            version = self._next_version(
                connection,
                table_name="commute_preferences",
                key_column="profile_id",
                key_value=preference.profile_id,
                expected_version=expected_version,
            )
            timestamp = utc_now_iso()
            connection.execute(
                "UPDATE commute_preferences SET is_current = 0 "
                "WHERE profile_id = ? AND is_current = 1",
                (preference.profile_id,),
            )
            connection.execute(
                """
                INSERT INTO commute_preferences(
                    profile_id, version, is_current, payload_json,
                    fingerprint, actor, source, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?, ?)
                """,
                (
                    preference.profile_id,
                    version,
                    _json_dump(preference.semantic_dict()),
                    preference.fingerprint(),
                    preference.actor,
                    preference.source,
                    timestamp,
                ),
            )
        return self.get_commute_preference(preference.profile_id)  # type: ignore[return-value]

    def get_commute_preference(
        self,
        profile_id: str = "primary",
    ) -> CommutePreference | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM commute_preferences
                WHERE profile_id = ? AND is_current = 1
                """,
                (profile_id.strip() or "primary",),
            ).fetchone()
        if row is None:
            return None
        return CommutePreference.from_dict(
            {
                **_json_load(row["payload_json"]),
                "profile_id": row["profile_id"],
                "version": row["version"],
                "actor": row["actor"],
                "source": row["source"],
                "created_at": row["created_at"],
            }
        )

    def grant_location_storage_authorization(
        self,
        authorization: LocationStorageAuthorization,
    ) -> LocationStorageAuthorization:
        authorization.validate()
        if authorization.status != AuthorizationStatus.GRANTED.value:
            raise ValueError("新建本地位置授权必须是granted状态")
        with self.career_repository._connection() as connection:
            connection.execute(
                """
                INSERT INTO candidate_location_storage_authorizations(
                    authorization_id, profile_id, max_precision, purpose,
                    status, granted_at, revoked_at, purged_at
                ) VALUES (?, ?, ?, ?, 'granted', ?, '', '')
                """,
                (
                    authorization.authorization_id,
                    authorization.profile_id,
                    authorization.max_precision,
                    authorization.purpose,
                    authorization.granted_at,
                ),
            )
            self._record_audit(
                connection,
                profile_id=authorization.profile_id,
                event_type="location_storage_authorization_granted",
                authorization_id=authorization.authorization_id,
                precision=authorization.max_precision,
                purpose=authorization.purpose,
                timestamp=authorization.granted_at,
            )
        return self.get_location_storage_authorization(authorization.authorization_id)  # type: ignore[return-value]

    @staticmethod
    def _storage_authorization_from_row(
        row: sqlite3.Row,
    ) -> LocationStorageAuthorization:
        authorization = LocationStorageAuthorization(
            authorization_id=str(row["authorization_id"]),
            profile_id=str(row["profile_id"]),
            max_precision=str(row["max_precision"]),
            purpose=str(row["purpose"]),
            status=str(row["status"]),
            granted_at=str(row["granted_at"]),
            revoked_at=str(row["revoked_at"]),
            purged_at=str(row["purged_at"]),
        )
        authorization.validate()
        return authorization

    def get_location_storage_authorization(
        self,
        authorization_id: str,
    ) -> LocationStorageAuthorization | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM candidate_location_storage_authorizations
                WHERE authorization_id = ?
                """,
                (authorization_id,),
            ).fetchone()
        return self._storage_authorization_from_row(row) if row is not None else None

    def list_location_storage_authorizations(
        self,
        profile_id: str = "primary",
    ) -> list[LocationStorageAuthorization]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_location_storage_authorizations
                WHERE profile_id = ?
                ORDER BY granted_at DESC, authorization_id
                """,
                (profile_id.strip() or "primary",),
            ).fetchall()
        return [self._storage_authorization_from_row(row) for row in rows]

    def revoke_location_storage_authorization(
        self,
        authorization_id: str,
        *,
        purge_private_values: bool = True,
    ) -> LocationStorageAuthorization:
        timestamp = utc_now_iso()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM candidate_location_storage_authorizations
                WHERE authorization_id = ?
                """,
                (authorization_id,),
            ).fetchone()
            if row is None:
                raise KeyError("本地位置授权不存在")
            profile_id = str(row["profile_id"])
            if str(row["status"]) != AuthorizationStatus.REVOKED.value:
                purged_count = 0
                if purge_private_values:
                    affected_anchors = connection.execute(
                        """
                        SELECT anchor.anchor_id, anchor.version, anchor.payload_json
                        FROM candidate_location_private_values AS private_value
                        JOIN candidate_location_anchors AS anchor
                          ON anchor.anchor_id = private_value.anchor_id
                         AND anchor.version = private_value.anchor_version
                        WHERE private_value.storage_authorization_id = ?
                          AND anchor.is_current = 1
                        """,
                        (authorization_id,),
                    ).fetchall()
                    purged_count = connection.execute(
                        """
                        DELETE FROM candidate_location_private_values
                        WHERE storage_authorization_id = ?
                        """,
                        (authorization_id,),
                    ).rowcount
                    for affected_anchor in affected_anchors:
                        anchor_payload = _json_load(
                            affected_anchor["payload_json"]
                        )
                        anchor_payload["has_private_location"] = False
                        connection.execute(
                            """
                            UPDATE candidate_location_anchors
                            SET payload_json = ?, fingerprint = ?
                            WHERE anchor_id = ? AND version = ?
                            """,
                            (
                                _json_dump(anchor_payload),
                                semantic_fingerprint(anchor_payload),
                                affected_anchor["anchor_id"],
                                affected_anchor["version"],
                            ),
                        )
                connection.execute(
                    """
                    UPDATE candidate_location_storage_authorizations
                    SET status = 'revoked', revoked_at = ?, purged_at = ?
                    WHERE authorization_id = ?
                    """,
                    (
                        timestamp,
                        timestamp if purge_private_values else "",
                        authorization_id,
                    ),
                )
                self._record_audit(
                    connection,
                    profile_id=profile_id,
                    event_type="location_storage_authorization_revoked",
                    authorization_id=authorization_id,
                    precision=str(row["max_precision"]),
                    purpose=str(row["purpose"]),
                    details={"privateValuePurgeCount": max(0, purged_count)},
                    timestamp=timestamp,
                )
        return self.get_location_storage_authorization(authorization_id)  # type: ignore[return-value]

    @staticmethod
    def _assert_storage_grant(
        connection: sqlite3.Connection,
        *,
        authorization_id: str,
        profile_id: str,
        precision: str,
    ) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT * FROM candidate_location_storage_authorizations
            WHERE authorization_id = ?
            """,
            (authorization_id,),
        ).fetchone()
        if row is None or str(row["status"]) != AuthorizationStatus.GRANTED.value:
            raise CandidateLocationAuthorizationError(
                "保存私有位置需要有效且未撤销的本地保存授权"
            )
        if str(row["profile_id"]) != profile_id:
            raise CandidateLocationAuthorizationError("本地保存授权不属于当前档案")
        if LOCATION_PRECISION_RANK[str(row["max_precision"])] < LOCATION_PRECISION_RANK[precision]:
            raise CandidateLocationAuthorizationError("私有位置精度超过本地保存授权范围")
        return row

    def save_candidate_location_anchor(
        self,
        anchor: CandidateLocationAnchor,
        *,
        private_location: PrivateCandidateLocation | None = None,
        storage_authorization_id: str = "",
        expected_version: int | None = None,
        expected_collection_fingerprint: str | None = None,
    ) -> CandidateLocationAnchor:
        anchor.validate()
        if private_location is not None:
            private_location.validate()
            anchor.saved_precision = private_location.precision
            anchor.has_private_location = True
        elif LOCATION_PRECISION_RANK[anchor.saved_precision] > LOCATION_PRECISION_RANK["county"]:
            raise ValueError("无私有位置值时保存精度不能高于区县")
        else:
            anchor.has_private_location = False
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_collection_fingerprint = self._current_collection_fingerprint(
                connection,
                table_name="candidate_location_anchors",
                id_column="anchor_id",
                profile_id=anchor.profile_id,
            )
            self._assert_fingerprint(
                domain="candidate_location_anchor_collection",
                expected_fingerprint=expected_collection_fingerprint,
                current_fingerprint=current_collection_fingerprint,
            )
            if private_location is not None:
                self._assert_storage_grant(
                    connection,
                    authorization_id=storage_authorization_id,
                    profile_id=anchor.profile_id,
                    precision=private_location.precision,
                )
            version = self._next_version(
                connection,
                table_name="candidate_location_anchors",
                key_column="anchor_id",
                key_value=anchor.anchor_id,
                expected_version=expected_version,
            )
            timestamp = utc_now_iso()
            existing = connection.execute(
                """
                SELECT profile_id FROM candidate_location_anchors
                WHERE anchor_id = ? AND is_current = 1
                """,
                (anchor.anchor_id,),
            ).fetchone()
            if existing is not None and str(existing["profile_id"]) != anchor.profile_id:
                raise ValueError("位置锚点标识已属于另一候选人档案")
            connection.execute(
                "UPDATE candidate_location_anchors SET is_current = 0 "
                "WHERE anchor_id = ? AND is_current = 1",
                (anchor.anchor_id,),
            )
            # Precise history is deliberately not retained across public versions.
            purged_count = connection.execute(
                "DELETE FROM candidate_location_private_values WHERE anchor_id = ?",
                (anchor.anchor_id,),
            ).rowcount
            payload = anchor.semantic_dict()
            payload["has_private_location"] = private_location is not None
            connection.execute(
                """
                INSERT INTO candidate_location_anchors(
                    anchor_id, profile_id, version, is_current, payload_json,
                    fingerprint, actor, source, created_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?)
                """,
                (
                    anchor.anchor_id,
                    anchor.profile_id,
                    version,
                    _json_dump(payload),
                    semantic_fingerprint(payload),
                    anchor.actor,
                    anchor.source,
                    timestamp,
                ),
            )
            if private_location is not None:
                private_payload = {
                    "precision": private_location.precision,
                    "address_text": private_location.address_text,
                    "station_text": private_location.station_text,
                    "landmark_text": private_location.landmark_text,
                    "latitude": private_location.latitude,
                    "longitude": private_location.longitude,
                }
                connection.execute(
                    """
                    INSERT INTO candidate_location_private_values(
                        anchor_id, anchor_version, payload_json,
                        storage_authorization_id, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        anchor.anchor_id,
                        version,
                        _json_dump(private_payload),
                        storage_authorization_id,
                        timestamp,
                    ),
                )
                self._record_audit(
                    connection,
                    profile_id=anchor.profile_id,
                    event_type="private_location_saved",
                    authorization_id=storage_authorization_id,
                    anchor_id=anchor.anchor_id,
                    precision=private_location.precision,
                    purpose="candidate_location_storage",
                    details={"anchorVersion": version},
                    timestamp=timestamp,
                )
            elif purged_count:
                self._record_audit(
                    connection,
                    profile_id=anchor.profile_id,
                    event_type="private_location_purged_on_anchor_update",
                    anchor_id=anchor.anchor_id,
                    precision=anchor.saved_precision,
                    purpose="privacy_minimization",
                    details={"privateValuePurgeCount": max(0, purged_count)},
                    timestamp=timestamp,
                )
        return self.get_candidate_location_anchor(anchor.anchor_id)  # type: ignore[return-value]

    @staticmethod
    def _anchor_from_row(row: sqlite3.Row) -> CandidateLocationAnchor:
        return CandidateLocationAnchor.from_dict(
            {
                **_json_load(row["payload_json"]),
                "anchor_id": row["anchor_id"],
                "profile_id": row["profile_id"],
                "version": row["version"],
                "actor": row["actor"],
                "source": row["source"],
                "created_at": row["created_at"],
            }
        )

    def get_candidate_location_anchor(
        self,
        anchor_id: str,
    ) -> CandidateLocationAnchor | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM candidate_location_anchors
                WHERE anchor_id = ? AND is_current = 1
                """,
                (anchor_id,),
            ).fetchone()
        return self._anchor_from_row(row) if row is not None else None

    def list_candidate_location_anchors(
        self,
        profile_id: str = "primary",
    ) -> list[CandidateLocationAnchor]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_location_anchors
                WHERE profile_id = ? AND is_current = 1
                ORDER BY created_at DESC, anchor_id
                """,
                (profile_id.strip() or "primary",),
            ).fetchall()
        return [self._anchor_from_row(row) for row in rows]

    def candidate_location_anchor_collection_fingerprint(
        self,
        profile_id: str = "primary",
    ) -> str:
        with self.career_repository._connection() as connection:
            return self._current_collection_fingerprint(
                connection,
                table_name="candidate_location_anchors",
                id_column="anchor_id",
                profile_id=profile_id.strip() or "primary",
            )

    def load_private_location_for_route(
        self,
        anchor_id: str,
    ) -> PrivateCandidateLocation | None:
        """Internal-only read; public DTO and model-context builders must not call it."""

        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT private_value.payload_json
                FROM candidate_location_private_values AS private_value
                JOIN candidate_location_anchors AS anchor
                  ON anchor.anchor_id = private_value.anchor_id
                 AND anchor.version = private_value.anchor_version
                 AND anchor.is_current = 1
                JOIN candidate_location_storage_authorizations AS authorization
                  ON authorization.authorization_id =
                     private_value.storage_authorization_id
                 AND authorization.status = 'granted'
                WHERE private_value.anchor_id = ?
                """,
                (anchor_id,),
            ).fetchone()
        if row is None:
            return None
        return PrivateCandidateLocation.from_storage_dict(
            _json_load(row["payload_json"])
        )

    def purge_private_candidate_location(
        self,
        anchor_id: str,
        *,
        expected_anchor_version: int,
        storage_authorization_id: str,
    ) -> int:
        timestamp = utc_now_iso()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            anchor = connection.execute(
                """
                SELECT profile_id, version, payload_json
                FROM candidate_location_anchors
                WHERE anchor_id = ? AND is_current = 1
                """,
                (anchor_id,),
            ).fetchone()
            if anchor is None:
                raise KeyError("候选人位置锚点不存在")
            current_version = int(anchor["version"])
            if current_version != expected_anchor_version:
                raise CandidateLocationVersionConflictError(
                    expected_anchor_version,
                    current_version,
                )
            private_row = connection.execute(
                """
                SELECT private_value.storage_authorization_id,
                       authorization.profile_id
                FROM candidate_location_private_values AS private_value
                JOIN candidate_location_storage_authorizations AS authorization
                  ON authorization.authorization_id =
                     private_value.storage_authorization_id
                WHERE private_value.anchor_id = ?
                  AND private_value.anchor_version = ?
                """,
                (anchor_id, current_version),
            ).fetchone()
            if private_row is None:
                return 0
            if (
                str(private_row["storage_authorization_id"])
                != storage_authorization_id
                or str(private_row["profile_id"]) != str(anchor["profile_id"])
            ):
                raise CandidateLocationAuthorizationError(
                    "私有位置清除授权与当前锚点不匹配"
                )
            count = connection.execute(
                """
                DELETE FROM candidate_location_private_values
                WHERE anchor_id = ? AND anchor_version = ?
                  AND storage_authorization_id = ?
                """,
                (anchor_id, current_version, storage_authorization_id),
            ).rowcount
            if count:
                payload = _json_load(anchor["payload_json"])
                payload["has_private_location"] = False
                connection.execute(
                    """
                    UPDATE candidate_location_anchors
                    SET payload_json = ?, fingerprint = ?
                    WHERE anchor_id = ? AND version = ?
                    """,
                    (
                        _json_dump(payload),
                        semantic_fingerprint(payload),
                        anchor_id,
                        current_version,
                    ),
                )
                self._record_audit(
                    connection,
                    profile_id=str(anchor["profile_id"]),
                    event_type="private_location_purged",
                    anchor_id=anchor_id,
                    purpose="user_requested_purge",
                    details={"privateValuePurgeCount": max(0, count)},
                    timestamp=timestamp,
                )
            return max(0, count)

    def save_preferred_region(
        self,
        region: PreferredRegion,
        *,
        expected_version: int | None = None,
        expected_collection_fingerprint: str | None = None,
    ) -> PreferredRegion:
        region.validate()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_collection_fingerprint = self._current_collection_fingerprint(
                connection,
                table_name="preferred_regions",
                id_column="region_id",
                profile_id=region.profile_id,
            )
            self._assert_fingerprint(
                domain="preferred_region_collection",
                expected_fingerprint=expected_collection_fingerprint,
                current_fingerprint=current_collection_fingerprint,
            )
            version = self._next_version(
                connection,
                table_name="preferred_regions",
                key_column="region_id",
                key_value=region.region_id,
                expected_version=expected_version,
            )
            existing = connection.execute(
                "SELECT profile_id FROM preferred_regions "
                "WHERE region_id = ? AND is_current = 1",
                (region.region_id,),
            ).fetchone()
            if existing is not None and str(existing["profile_id"]) != region.profile_id:
                raise ValueError("偏好区域标识已属于另一候选人档案")
            timestamp = utc_now_iso()
            connection.execute(
                "UPDATE preferred_regions SET is_current = 0 "
                "WHERE region_id = ? AND is_current = 1",
                (region.region_id,),
            )
            connection.execute(
                """
                INSERT INTO preferred_regions(
                    region_id, profile_id, version, is_current, payload_json,
                    fingerprint, actor, source, created_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?)
                """,
                (
                    region.region_id,
                    region.profile_id,
                    version,
                    _json_dump(region.semantic_dict()),
                    region.fingerprint(),
                    region.actor,
                    region.source,
                    timestamp,
                ),
            )
        return self.get_preferred_region(region.region_id)  # type: ignore[return-value]

    @staticmethod
    def _region_from_row(row: sqlite3.Row) -> PreferredRegion:
        return PreferredRegion.from_dict(
            {
                **_json_load(row["payload_json"]),
                "region_id": row["region_id"],
                "profile_id": row["profile_id"],
                "version": row["version"],
                "actor": row["actor"],
                "source": row["source"],
                "created_at": row["created_at"],
            }
        )

    def get_preferred_region(self, region_id: str) -> PreferredRegion | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM preferred_regions "
                "WHERE region_id = ? AND is_current = 1",
                (region_id,),
            ).fetchone()
        return self._region_from_row(row) if row is not None else None

    def list_preferred_regions(
        self,
        profile_id: str = "primary",
    ) -> list[PreferredRegion]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM preferred_regions
                WHERE profile_id = ? AND is_current = 1
                ORDER BY json_extract(payload_json, '$.priority') DESC,
                         created_at DESC, region_id
                """,
                (profile_id.strip() or "primary",),
            ).fetchall()
        return [self._region_from_row(row) for row in rows]

    def preferred_region_collection_fingerprint(
        self,
        profile_id: str = "primary",
    ) -> str:
        with self.career_repository._connection() as connection:
            return self._current_collection_fingerprint(
                connection,
                table_name="preferred_regions",
                id_column="region_id",
                profile_id=profile_id.strip() or "primary",
            )

    def save_opportunity_location(
        self,
        location: OpportunityLocation,
        *,
        expected_version: int | None = None,
    ) -> OpportunityLocation:
        location.validate()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            version = self._next_version(
                connection,
                table_name="opportunity_locations",
                key_column="opportunity_id",
                key_value=location.opportunity_id,
                expected_version=expected_version,
            )
            timestamp = utc_now_iso()
            connection.execute(
                "UPDATE opportunity_locations SET is_current = 0 "
                "WHERE opportunity_id = ? AND is_current = 1",
                (location.opportunity_id,),
            )
            connection.execute(
                """
                INSERT INTO opportunity_locations(
                    opportunity_id, version, is_current, payload_json,
                    fingerprint, actor, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    location.opportunity_id,
                    version,
                    _json_dump(location.storage_dict()),
                    location.fingerprint(),
                    location.actor,
                    timestamp,
                ),
            )
        return self.get_opportunity_location(location.opportunity_id)  # type: ignore[return-value]

    def sync_legacy_opportunity_location(
        self,
        opportunity: JobOpportunity,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> OpportunityLocation | None:
        """Compatibility bridge for old city strings; never infers hierarchy."""

        if connection is not None:
            return self._sync_legacy_opportunity_location_in_connection(
                connection,
                opportunity,
            )
        with self.career_repository._connection() as owned_connection:
            owned_connection.execute("BEGIN IMMEDIATE")
            return self._sync_legacy_opportunity_location_in_connection(
                owned_connection,
                opportunity,
            )

    @staticmethod
    def _opportunity_location_from_row(
        row: sqlite3.Row | None,
    ) -> OpportunityLocation | None:
        if row is None:
            return None
        return OpportunityLocation.from_dict(
            {
                **_json_load(row["payload_json"]),
                "opportunity_id": row["opportunity_id"],
                "version": row["version"],
                "actor": row["actor"],
                "created_at": row["created_at"],
            }
        )

    def _sync_legacy_opportunity_location_in_connection(
        self,
        connection: sqlite3.Connection,
        opportunity: JobOpportunity,
    ) -> OpportunityLocation | None:
        row = connection.execute(
            """
            SELECT * FROM opportunity_locations
            WHERE opportunity_id = ? AND is_current = 1
            """,
            (opportunity.opportunity_id,),
        ).fetchone()
        current = self._opportunity_location_from_row(row)

        raw_city = opportunity.city.strip()
        if not raw_city:
            return current
        if current is not None and current.source_type != "legacy_opportunity_city":
            return current
        source_reference = (
            opportunity.source_url.strip()
            or f"opportunity:{opportunity.opportunity_id}"
        )
        if (
            current is not None
            and current.raw_text == raw_city
            and current.source_reference == source_reference
        ):
            return current
        compatibility_location = OpportunityLocation(
            opportunity_id=opportunity.opportunity_id,
            raw_text=raw_city,
            source_type="legacy_opportunity_city",
            source_reference=source_reference,
            structured_precision="unknown",
            address_sufficient_for_routing=False,
            actor="compatibility_sync",
        )
        compatibility_location.validate()
        version = (current.version if current is not None else 0) + 1
        timestamp = utc_now_iso()
        connection.execute(
            "UPDATE opportunity_locations SET is_current = 0 "
            "WHERE opportunity_id = ? AND is_current = 1",
            (opportunity.opportunity_id,),
        )
        connection.execute(
            """
            INSERT INTO opportunity_locations(
                opportunity_id, version, is_current, payload_json,
                fingerprint, actor, created_at
            ) VALUES (?, ?, 1, ?, ?, ?, ?)
            """,
            (
                compatibility_location.opportunity_id,
                version,
                _json_dump(compatibility_location.storage_dict()),
                compatibility_location.fingerprint(),
                compatibility_location.actor,
                timestamp,
            ),
        )
        compatibility_location.version = version
        compatibility_location.created_at = timestamp
        return compatibility_location

    def get_opportunity_location(
        self,
        opportunity_id: str,
    ) -> OpportunityLocation | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM opportunity_locations
                WHERE opportunity_id = ? AND is_current = 1
                """,
                (opportunity_id,),
            ).fetchone()
        return self._opportunity_location_from_row(row)

    def grant_route_authorization(
        self,
        authorization: RouteAuthorization,
    ) -> RouteAuthorization:
        authorization.validate()
        if authorization.status != AuthorizationStatus.GRANTED.value:
            raise ValueError("新建路线授权必须是granted状态")
        with self.career_repository._connection() as connection:
            connection.execute(
                """
                INSERT INTO route_authorizations(
                    authorization_id, profile_id, provider_name,
                    max_precision, purpose, single_use, status,
                    granted_at, consumed_at, revoked_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'granted', ?, '', '')
                """,
                (
                    authorization.authorization_id,
                    authorization.profile_id,
                    authorization.provider_name,
                    authorization.max_precision,
                    authorization.purpose,
                    int(authorization.single_use),
                    authorization.granted_at,
                ),
            )
            self._record_audit(
                connection,
                profile_id=authorization.profile_id,
                event_type="route_authorization_granted",
                authorization_id=authorization.authorization_id,
                precision=authorization.max_precision,
                provider_name=authorization.provider_name,
                purpose=authorization.purpose,
                timestamp=authorization.granted_at,
            )
        return self.get_route_authorization(authorization.authorization_id)  # type: ignore[return-value]

    @staticmethod
    def _route_authorization_from_row(row: sqlite3.Row) -> RouteAuthorization:
        authorization = RouteAuthorization(
            authorization_id=str(row["authorization_id"]),
            profile_id=str(row["profile_id"]),
            provider_name=str(row["provider_name"]),
            max_precision=str(row["max_precision"]),
            purpose=str(row["purpose"]),
            single_use=bool(row["single_use"]),
            status=str(row["status"]),
            granted_at=str(row["granted_at"]),
            consumed_at=str(row["consumed_at"]),
            revoked_at=str(row["revoked_at"]),
        )
        authorization.validate()
        return authorization

    def get_route_authorization(
        self,
        authorization_id: str,
    ) -> RouteAuthorization | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM route_authorizations WHERE authorization_id = ?",
                (authorization_id,),
            ).fetchone()
        return self._route_authorization_from_row(row) if row is not None else None

    def list_route_authorizations(
        self,
        profile_id: str = "primary",
    ) -> list[RouteAuthorization]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM route_authorizations
                WHERE profile_id = ?
                ORDER BY granted_at DESC, authorization_id
                """,
                (profile_id.strip() or "primary",),
            ).fetchall()
        return [self._route_authorization_from_row(row) for row in rows]

    def revoke_route_authorization(
        self,
        authorization_id: str,
    ) -> RouteAuthorization:
        timestamp = utc_now_iso()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM route_authorizations WHERE authorization_id = ?",
                (authorization_id,),
            ).fetchone()
            if row is None:
                raise KeyError("路线授权不存在")
            if str(row["status"]) != AuthorizationStatus.REVOKED.value:
                connection.execute(
                    """
                    UPDATE route_authorizations
                    SET status = 'revoked', revoked_at = ?
                    WHERE authorization_id = ?
                    """,
                    (timestamp, authorization_id),
                )
                self._record_audit(
                    connection,
                    profile_id=str(row["profile_id"]),
                    event_type="route_authorization_revoked",
                    authorization_id=authorization_id,
                    precision=str(row["max_precision"]),
                    provider_name=str(row["provider_name"]),
                    purpose=str(row["purpose"]),
                    timestamp=timestamp,
                )
        return self.get_route_authorization(authorization_id)  # type: ignore[return-value]

    def claim_route_authorization_for_use(
        self,
        authorization_id: str,
        *,
        profile_id: str,
        provider_name: str,
        precision: str,
        purpose: str = "commute_assessment",
    ) -> RouteAuthorization:
        """Atomically consume single-use grants before any provider boundary."""

        timestamp = utc_now_iso()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM route_authorizations WHERE authorization_id = ?",
                (authorization_id,),
            ).fetchone()
            if row is None:
                raise CandidateLocationAuthorizationError("路线授权不存在")
            authorization = self._route_authorization_from_row(row)
            if authorization.status != AuthorizationStatus.GRANTED.value:
                raise CandidateLocationAuthorizationError("路线授权已撤销或已消费")
            if authorization.profile_id != profile_id:
                raise CandidateLocationAuthorizationError("路线授权不属于当前档案")
            if authorization.provider_name != provider_name:
                raise CandidateLocationAuthorizationError("路线授权提供方不匹配")
            if authorization.purpose != purpose:
                raise CandidateLocationAuthorizationError("路线授权用途不匹配")
            if LOCATION_PRECISION_RANK[authorization.max_precision] < LOCATION_PRECISION_RANK[precision]:
                raise CandidateLocationAuthorizationError("路线发送精度超过授权范围")
            if authorization.single_use:
                changed = connection.execute(
                    """
                    UPDATE route_authorizations
                    SET status = 'consumed', consumed_at = ?
                    WHERE authorization_id = ? AND status = 'granted'
                    """,
                    (timestamp, authorization_id),
                ).rowcount
                if changed != 1:
                    raise CandidateLocationAuthorizationError("一次性路线授权已被消费")
            self._record_audit(
                connection,
                profile_id=profile_id,
                event_type="route_provider_send_authorized",
                authorization_id=authorization_id,
                precision=precision,
                provider_name=provider_name,
                purpose=purpose,
                details={"singleUse": authorization.single_use},
                timestamp=timestamp,
            )
        return self.get_route_authorization(authorization_id)  # type: ignore[return-value]

    def save_commute_assessment(
        self,
        assessment: CommuteAssessment,
    ) -> CommuteAssessment:
        assessment.validate()
        with self.career_repository._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE commute_assessments
                SET is_current = 0
                WHERE profile_id = ? AND opportunity_id = ? AND is_current = 1
                """,
                (assessment.profile_id, assessment.opportunity_id),
            )
            connection.execute(
                """
                INSERT INTO commute_assessments(
                    assessment_id, profile_id, opportunity_id, is_current,
                    state, payload_json, input_fingerprint, created_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    assessment.assessment_id,
                    assessment.profile_id,
                    assessment.opportunity_id,
                    assessment.state,
                    _json_dump(assessment.to_storage_dict()),
                    assessment.input_fingerprint,
                    assessment.created_at,
                ),
            )
        return self.get_commute_assessment(
            assessment.profile_id,
            assessment.opportunity_id,
        )  # type: ignore[return-value]

    def get_commute_assessment(
        self,
        profile_id: str,
        opportunity_id: str,
    ) -> CommuteAssessment | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM commute_assessments
                WHERE profile_id = ? AND opportunity_id = ? AND is_current = 1
                """,
                (profile_id.strip() or "primary", opportunity_id),
            ).fetchone()
        if row is None:
            return None
        return CommuteAssessment.from_dict(
            {
                **_json_load(row["payload_json"]),
                "assessment_id": row["assessment_id"],
                "profile_id": row["profile_id"],
                "opportunity_id": row["opportunity_id"],
                "state": row["state"],
                "input_fingerprint": row["input_fingerprint"],
                "created_at": row["created_at"],
            }
        )

    def list_privacy_audit_events(
        self,
        profile_id: str = "primary",
        *,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        normalized_limit = min(max(int(limit), 1), 1000)
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM location_privacy_audit_events
                WHERE profile_id = ?
                ORDER BY created_at DESC, audit_id DESC
                LIMIT ?
                """,
                (profile_id.strip() or "primary", normalized_limit),
            ).fetchall()
        return [
            {
                "auditId": str(row["audit_id"]),
                "profileId": str(row["profile_id"]),
                "eventType": str(row["event_type"]),
                "authorizationId": str(row["authorization_id"]),
                "anchorId": str(row["anchor_id"]),
                "precision": str(row["precision"]),
                "providerName": str(row["provider_name"]),
                "purpose": str(row["purpose"]),
                "details": _json_load(row["payload_json"]),
                "createdAt": str(row["created_at"]),
            }
            for row in rows
        ]

    def public_snapshot(
        self,
        profile_id: str = "primary",
        *,
        provider_capabilities: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        normalized_id = profile_id.strip() or "primary"
        recruitment = self.get_recruitment_process_preference(normalized_id)
        anchors = self.list_candidate_location_anchors(normalized_id)
        regions = self.list_preferred_regions(normalized_id)
        commute = self.get_commute_preference(normalized_id)
        fingerprints = {
            "recruitmentProcess": recruitment.fingerprint() if recruitment else "",
            "locationAnchors": self.candidate_location_anchor_collection_fingerprint(
                normalized_id
            ),
            "preferredRegions": self.preferred_region_collection_fingerprint(
                normalized_id
            ),
            "commute": commute.fingerprint() if commute else "",
        }
        return {
            "contractVersion": LOCATION_CONTRACT_VERSION,
            "profileId": normalized_id,
            "fingerprints": fingerprints,
            "recruitmentProcessPreference": (
                recruitment.to_public_dict() if recruitment else None
            ),
            "candidateLocationAnchors": [
                anchor.to_public_dict() for anchor in anchors
            ],
            "preferredRegions": [region.to_public_dict() for region in regions],
            "commutePreference": commute.to_public_dict() if commute else None,
            "authorizations": {
                "locationStorage": [
                    item.to_public_dict()
                    for item in self.list_location_storage_authorizations(normalized_id)
                ],
                "route": [
                    item.to_public_dict()
                    for item in self.list_route_authorizations(normalized_id)
                ],
            },
            "providerCapabilities": provider_capabilities or [],
            "privacy": {
                "exactLocationReturned": False,
                "modelContextIncludesExactLocation": False,
            },
        }
