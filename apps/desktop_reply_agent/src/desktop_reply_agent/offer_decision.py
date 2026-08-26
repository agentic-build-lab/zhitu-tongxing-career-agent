from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator, Sequence
from uuid import uuid4

from .offer_models import (
    OFFER_TERM_CODES,
    OfferCalculation,
    OfferClaimType,
    OfferDecisionPreferences,
    OfferInference,
    OfferLifecycleStatus,
    OfferMetric,
    OfferPackage,
    OfferResolutionStatus,
    OfferReviewStatus,
    OfferScenario,
    OfferScenarioStatus,
    OfferSourceType,
    OfferTermClaim,
    OfferTermResolution,
    OfferVersion,
    OfferVersionStatus,
    semantic_fingerprint,
    utc_now_iso,
)


CALCULATION_POLICY_VERSION = "offer_calc_v1"
COMPARISON_POLICY_VERSION = "offer_compare_v1"


@dataclass(frozen=True, slots=True)
class OfferTermsReadSnapshot:
    """Confirmed Offer inputs captured from one SQLite read transaction."""

    version: OfferVersion
    current_terms_fingerprint: str
    resolved_claims: dict[str, OfferTermClaim]


class OfferDecisionRepository:
    """SQLite adapter for the v10 Offer tables owned by the career database."""

    def __init__(self, database: Path | object) -> None:
        raw_path = getattr(database, "path", database)
        self.path = Path(raw_path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @contextmanager
    def _read_snapshot(self) -> Iterator[sqlite3.Connection]:
        """Open an explicit query-only transaction with one stable WAL snapshot."""

        connection = self._connect()
        try:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _package_from_row(row: sqlite3.Row) -> OfferPackage:
        package = OfferPackage(
            offer_id=str(row["offer_id"]),
            opportunity_id=str(row["opportunity_id"]),
            lifecycle_status=OfferLifecycleStatus(str(row["lifecycle_status"])),
            current_version_id=str(row["current_version_id"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        package.validate()
        return package

    @staticmethod
    def _version_from_row(row: sqlite3.Row) -> OfferVersion:
        version = OfferVersion(
            offer_version_id=str(row["offer_version_id"]),
            offer_id=str(row["offer_id"]),
            version=int(row["version"]),
            supersedes_version_id=str(row["supersedes_version_id"]),
            status=OfferVersionStatus(str(row["status"])),
            source_label=str(row["source_label"]),
            source_fingerprint=str(row["source_fingerprint"]),
            terms_fingerprint=str(row["terms_fingerprint"]),
            created_by=str(row["created_by"]),
            created_at=str(row["created_at"]),
            confirmed_at=str(row["confirmed_at"]),
        )
        version.validate()
        return version

    @staticmethod
    def _claim_from_row(row: sqlite3.Row) -> OfferTermClaim:
        claim = OfferTermClaim(
            claim_id=str(row["claim_id"]),
            offer_version_id=str(row["offer_version_id"]),
            term_code=str(row["term_code"]),
            value=json.loads(str(row["value_json"])),
            claim_type=OfferClaimType(str(row["claim_type"])),
            source_type=OfferSourceType(str(row["source_type"])),
            source_reference=str(row["source_reference"]),
            source_excerpt=str(row["source_excerpt"]),
            confidence=int(row["confidence"]),
            review_status=OfferReviewStatus(str(row["review_status"])),
            content_hash=str(row["content_hash"]),
            created_at=str(row["created_at"]),
        )
        claim.validate()
        return claim

    @staticmethod
    def _resolution_from_row(row: sqlite3.Row) -> OfferTermResolution:
        resolution = OfferTermResolution(
            offer_version_id=str(row["offer_version_id"]),
            term_code=str(row["term_code"]),
            selected_claim_id=str(row["selected_claim_id"]),
            resolution_status=OfferResolutionStatus(str(row["resolution_status"])),
            user_note=str(row["user_note"]),
            updated_at=str(row["updated_at"]),
        )
        resolution.validate()
        return resolution

    def create_offer(
        self,
        opportunity_id: str,
        *,
        source_label: str = "",
        source_fingerprint: str = "",
        created_by: str = "user",
    ) -> tuple[OfferPackage, OfferVersion]:
        normalized_opportunity = opportunity_id.strip()
        if not normalized_opportunity:
            raise ValueError("岗位标识不能为空")
        if source_fingerprint and len(source_fingerprint) != 64:
            raise ValueError("Offer来源指纹无效")
        now = utc_now_iso()
        package = OfferPackage(
            offer_id=f"offer_{uuid4().hex}",
            opportunity_id=normalized_opportunity,
            created_at=now,
            updated_at=now,
        )
        version = OfferVersion(
            offer_version_id=f"offer_version_{uuid4().hex}",
            offer_id=package.offer_id,
            version=1,
            source_label=source_label.strip(),
            source_fingerprint=source_fingerprint.strip(),
            created_by=created_by.strip() or "user",
            created_at=now,
        )
        package.validate()
        version.validate()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT offer_id FROM offer_packages WHERE opportunity_id = ?",
                (normalized_opportunity,),
            ).fetchone()
            if existing is not None:
                raise ValueError("当前岗位已经存在Offer记录")
            connection.execute(
                """
                INSERT INTO offer_packages(
                    offer_id, opportunity_id, lifecycle_status,
                    current_version_id, created_at, updated_at
                ) VALUES (?, ?, ?, '', ?, ?)
                """,
                (
                    package.offer_id,
                    package.opportunity_id,
                    package.lifecycle_status.value,
                    package.created_at,
                    package.updated_at,
                ),
            )
            self._insert_version(connection, version)
        return package, version

    @staticmethod
    def _insert_version(connection: sqlite3.Connection, version: OfferVersion) -> None:
        connection.execute(
            """
            INSERT INTO offer_versions(
                offer_version_id, offer_id, version, supersedes_version_id,
                status, source_label, source_fingerprint, terms_fingerprint,
                created_by, created_at, confirmed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version.offer_version_id,
                version.offer_id,
                version.version,
                version.supersedes_version_id,
                version.status.value,
                version.source_label,
                version.source_fingerprint,
                version.terms_fingerprint,
                version.created_by,
                version.created_at,
                version.confirmed_at,
            ),
        )

    def get_package(self, offer_id: str) -> OfferPackage | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM offer_packages WHERE offer_id = ?",
                (offer_id.strip(),),
            ).fetchone()
        return self._package_from_row(row) if row is not None else None

    def get_package_for_opportunity(self, opportunity_id: str) -> OfferPackage | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM offer_packages
                WHERE opportunity_id = ?
                ORDER BY updated_at DESC, offer_id LIMIT 1
                """,
                (opportunity_id.strip(),),
            ).fetchone()
        return self._package_from_row(row) if row is not None else None

    def list_packages(self) -> list[OfferPackage]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM offer_packages ORDER BY updated_at DESC, offer_id"
            ).fetchall()
        return [self._package_from_row(row) for row in rows]

    def get_version(self, offer_version_id: str) -> OfferVersion | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM offer_versions WHERE offer_version_id = ?",
                (offer_version_id.strip(),),
            ).fetchone()
        return self._version_from_row(row) if row is not None else None

    def list_versions(self, offer_id: str) -> list[OfferVersion]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM offer_versions WHERE offer_id = ?
                ORDER BY version DESC, offer_version_id
                """,
                (offer_id.strip(),),
            ).fetchall()
        return [self._version_from_row(row) for row in rows]

    @staticmethod
    def _require_draft(
        connection: sqlite3.Connection,
        offer_version_id: str,
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM offer_versions WHERE offer_version_id = ?",
            (offer_version_id.strip(),),
        ).fetchone()
        if row is None:
            raise ValueError("Offer版本不存在")
        if str(row["status"]) != OfferVersionStatus.DRAFT.value:
            raise ValueError("已确认或已取代的Offer版本不可原地修改，请创建修订版")
        return row

    def add_claim(self, claim: OfferTermClaim, *, actor: str = "user") -> OfferTermClaim:
        normalized_actor = actor.strip().casefold()
        if claim.review_status is OfferReviewStatus.USER_CONFIRMED and normalized_actor != "user":
            raise ValueError("只有用户可以把Offer条款确认成事实")
        normalized = claim.with_content_hash()
        normalized.validate()
        with self._connection() as connection:
            self._require_draft(connection, normalized.offer_version_id)
            connection.execute(
                """
                INSERT INTO offer_term_claims(
                    claim_id, offer_version_id, term_code, value_json,
                    claim_type, source_type, source_reference, source_excerpt,
                    confidence, review_status, content_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized.claim_id,
                    normalized.offer_version_id,
                    normalized.term_code,
                    json.dumps(normalized.value, ensure_ascii=False, sort_keys=True),
                    normalized.claim_type.value,
                    normalized.source_type.value,
                    normalized.source_reference,
                    normalized.source_excerpt,
                    normalized.confidence,
                    normalized.review_status.value,
                    normalized.content_hash,
                    normalized.created_at,
                ),
            )
        return normalized

    def review_claim(
        self,
        claim_id: str,
        review_status: OfferReviewStatus,
        *,
        actor: str = "user",
    ) -> OfferTermClaim:
        if actor.strip().casefold() != "user":
            raise ValueError("只有用户可以复核Offer条款")
        normalized_status = OfferReviewStatus(review_status)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM offer_term_claims WHERE claim_id = ?",
                (claim_id.strip(),),
            ).fetchone()
            if row is None:
                raise ValueError("Offer条款声明不存在")
            self._require_draft(connection, str(row["offer_version_id"]))
            reviewed = replace(
                self._claim_from_row(row),
                review_status=normalized_status,
                content_hash="",
            ).with_content_hash()
            connection.execute(
                """
                UPDATE offer_term_claims
                SET review_status = ?, content_hash = ?
                WHERE claim_id = ?
                """,
                (reviewed.review_status.value, reviewed.content_hash, reviewed.claim_id),
            )
        return reviewed

    def list_claims(self, offer_version_id: str) -> list[OfferTermClaim]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM offer_term_claims WHERE offer_version_id = ?
                ORDER BY term_code, claim_id
                """,
                (offer_version_id.strip(),),
            ).fetchall()
        return [self._claim_from_row(row) for row in rows]

    def resolve_term(
        self,
        resolution: OfferTermResolution,
        *,
        actor: str = "user",
    ) -> OfferTermResolution:
        if actor.strip().casefold() != "user":
            raise ValueError("只有用户可以确认、标记未知或标记冲突条款")
        resolution.validate()
        with self._connection() as connection:
            self._require_draft(connection, resolution.offer_version_id)
            if resolution.resolution_status is OfferResolutionStatus.CONFIRMED:
                row = connection.execute(
                    """
                    SELECT * FROM offer_term_claims
                    WHERE claim_id = ? AND offer_version_id = ? AND term_code = ?
                    """,
                    (
                        resolution.selected_claim_id,
                        resolution.offer_version_id,
                        resolution.term_code,
                    ),
                ).fetchone()
                if row is None:
                    raise ValueError("所选条款声明不属于当前Offer版本或条款")
                claim = self._claim_from_row(row)
                if claim.review_status is not OfferReviewStatus.USER_CONFIRMED:
                    raise ValueError("只有用户已复核的条款声明才能成为当前事实")
                if claim.claim_type is OfferClaimType.UNKNOWN:
                    raise ValueError("未知声明不能被确认为事实，请使用unknown决议")
            connection.execute(
                """
                INSERT INTO offer_term_resolutions(
                    offer_version_id, term_code, selected_claim_id,
                    resolution_status, user_note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(offer_version_id, term_code) DO UPDATE SET
                    selected_claim_id = excluded.selected_claim_id,
                    resolution_status = excluded.resolution_status,
                    user_note = excluded.user_note,
                    updated_at = excluded.updated_at
                """,
                (
                    resolution.offer_version_id,
                    resolution.term_code,
                    resolution.selected_claim_id,
                    resolution.resolution_status.value,
                    resolution.user_note,
                    resolution.updated_at,
                ),
            )
        return resolution

    def list_resolutions(self, offer_version_id: str) -> list[OfferTermResolution]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM offer_term_resolutions WHERE offer_version_id = ?
                ORDER BY term_code
                """,
                (offer_version_id.strip(),),
            ).fetchall()
        return [self._resolution_from_row(row) for row in rows]

    @staticmethod
    def _terms_fingerprint_from_connection(
        connection: sqlite3.Connection,
        offer_version_id: str,
    ) -> str:
        claim_rows = connection.execute(
            """
            SELECT term_code, value_json, claim_type, source_type,
                   source_reference, source_excerpt, confidence,
                   review_status, content_hash
            FROM offer_term_claims WHERE offer_version_id = ?
            ORDER BY term_code, content_hash, claim_id
            """,
            (offer_version_id,),
        ).fetchall()
        resolution_rows = connection.execute(
            """
            SELECT resolution.term_code, resolution.resolution_status,
                   resolution.user_note, claim.content_hash AS selected_content_hash
            FROM offer_term_resolutions AS resolution
            LEFT JOIN offer_term_claims AS claim
              ON claim.claim_id = resolution.selected_claim_id
            WHERE resolution.offer_version_id = ?
            ORDER BY resolution.term_code
            """,
            (offer_version_id,),
        ).fetchall()
        material = {
            "claims": [
                {
                    **dict(row),
                    "value_json": json.loads(str(row["value_json"])),
                }
                for row in claim_rows
            ],
            "resolutions": [dict(row) for row in resolution_rows],
        }
        return semantic_fingerprint(material)

    def terms_fingerprint(self, offer_version_id: str) -> str:
        normalized = offer_version_id.strip()
        with self._connection() as connection:
            exists = connection.execute(
                "SELECT 1 FROM offer_versions WHERE offer_version_id = ?",
                (normalized,),
            ).fetchone()
            if exists is None:
                raise ValueError("Offer版本不存在")
            return self._terms_fingerprint_from_connection(connection, normalized)

    def calculation_terms_snapshot(
        self,
        offer_version_id: str,
    ) -> OfferTermsReadSnapshot:
        """Read version, fingerprint, and resolved facts from one DB snapshot.

        Three independent autocommit reads can observe different WAL states if
        another connection changes the ledger between them. This method binds
        all authoritative calculation terms to one explicit read transaction.
        """

        normalized = offer_version_id.strip()
        with self._read_snapshot() as connection:
            row = connection.execute(
                "SELECT * FROM offer_versions WHERE offer_version_id = ?",
                (normalized,),
            ).fetchone()
            if row is None:
                raise ValueError("Offer版本不存在")
            version = self._version_from_row(row)
            current_terms_fingerprint = self._terms_fingerprint_from_connection(
                connection,
                normalized,
            )
            resolved_claims = self._resolved_claims_from_connection(
                connection,
                normalized,
            )
        return OfferTermsReadSnapshot(
            version=version,
            current_terms_fingerprint=current_terms_fingerprint,
            resolved_claims=resolved_claims,
        )

    def confirm_version(
        self,
        offer_version_id: str,
        *,
        actor: str = "user",
    ) -> OfferVersion:
        if actor.strip().casefold() != "user":
            raise ValueError("只有用户可以确认Offer版本")
        now = utc_now_iso()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._require_draft(connection, offer_version_id)
            resolutions = connection.execute(
                """
                SELECT resolution.*, claim.review_status, claim.claim_type
                FROM offer_term_resolutions AS resolution
                LEFT JOIN offer_term_claims AS claim
                  ON claim.claim_id = resolution.selected_claim_id
                WHERE resolution.offer_version_id = ?
                """,
                (offer_version_id,),
            ).fetchall()
            if not resolutions:
                raise ValueError("Offer版本至少要有一项用户决议后才能确认")
            for resolution in resolutions:
                if str(resolution["resolution_status"]) == OfferResolutionStatus.CONFIRMED.value:
                    if (
                        str(resolution["review_status"] or "")
                        != OfferReviewStatus.USER_CONFIRMED.value
                        or str(resolution["claim_type"] or "")
                        == OfferClaimType.UNKNOWN.value
                    ):
                        raise ValueError("Offer版本包含未经用户确认的事实")
            terms_fingerprint = self._terms_fingerprint_from_connection(
                connection,
                offer_version_id,
            )
            package = connection.execute(
                "SELECT * FROM offer_packages WHERE offer_id = ?",
                (str(row["offer_id"]),),
            ).fetchone()
            if package is None:
                raise ValueError("Offer记录不存在")
            old_current = str(package["current_version_id"])
            if old_current:
                connection.execute(
                    """
                    UPDATE offer_versions SET status = ?
                    WHERE offer_version_id = ? AND status = ?
                    """,
                    (
                        OfferVersionStatus.SUPERSEDED.value,
                        old_current,
                        OfferVersionStatus.USER_CONFIRMED.value,
                    ),
                )
            updated = connection.execute(
                """
                UPDATE offer_versions
                SET status = ?, terms_fingerprint = ?, confirmed_at = ?
                WHERE offer_version_id = ? AND status = ?
                """,
                (
                    OfferVersionStatus.USER_CONFIRMED.value,
                    terms_fingerprint,
                    now,
                    offer_version_id,
                    OfferVersionStatus.DRAFT.value,
                ),
            )
            if updated.rowcount != 1:
                raise RuntimeError("Offer版本在确认期间发生变化，请重试")
            connection.execute(
                """
                UPDATE offer_packages
                SET current_version_id = ?, lifecycle_status = ?, updated_at = ?
                WHERE offer_id = ?
                """,
                (
                    offer_version_id,
                    OfferLifecycleStatus.ACTIVE.value,
                    now,
                    str(row["offer_id"]),
                ),
            )
            confirmed_row = connection.execute(
                "SELECT * FROM offer_versions WHERE offer_version_id = ?",
                (offer_version_id,),
            ).fetchone()
        assert confirmed_row is not None
        return self._version_from_row(confirmed_row)

    def create_revision(
        self,
        offer_id: str,
        *,
        source_label: str = "",
        source_fingerprint: str = "",
        created_by: str = "user",
    ) -> OfferVersion:
        if source_fingerprint and len(source_fingerprint) != 64:
            raise ValueError("Offer来源指纹无效")
        now = utc_now_iso()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            package = connection.execute(
                "SELECT * FROM offer_packages WHERE offer_id = ?",
                (offer_id.strip(),),
            ).fetchone()
            if package is None:
                raise ValueError("Offer记录不存在")
            if str(package["lifecycle_status"]) != OfferLifecycleStatus.ACTIVE.value:
                raise ValueError("非活动Offer不能创建修订版")
            active_draft = connection.execute(
                """
                SELECT offer_version_id FROM offer_versions
                WHERE offer_id = ? AND status = ?
                """,
                (offer_id.strip(), OfferVersionStatus.DRAFT.value),
            ).fetchone()
            if active_draft is not None:
                raise ValueError("当前Offer已有待确认修订版")
            current_id = str(package["current_version_id"])
            if not current_id:
                raise ValueError("Offer尚无已确认版本，不能创建修订版")
            current = connection.execute(
                "SELECT * FROM offer_versions WHERE offer_version_id = ?",
                (current_id,),
            ).fetchone()
            if current is None:
                raise ValueError("当前Offer版本不存在")
            next_version = int(
                connection.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM offer_versions WHERE offer_id = ?",
                    (offer_id.strip(),),
                ).fetchone()[0]
            ) + 1
            revision = OfferVersion(
                offer_version_id=f"offer_version_{uuid4().hex}",
                offer_id=offer_id.strip(),
                version=next_version,
                supersedes_version_id=current_id,
                source_label=source_label.strip() or str(current["source_label"]),
                source_fingerprint=source_fingerprint.strip() or str(current["source_fingerprint"]),
                created_by=created_by.strip() or "user",
                created_at=now,
            )
            revision.validate()
            self._insert_version(connection, revision)
            claim_rows = connection.execute(
                "SELECT * FROM offer_term_claims WHERE offer_version_id = ? ORDER BY claim_id",
                (current_id,),
            ).fetchall()
            claim_id_map: dict[str, str] = {}
            for claim_row in claim_rows:
                new_claim_id = f"offer_claim_{uuid4().hex}"
                claim_id_map[str(claim_row["claim_id"])] = new_claim_id
                connection.execute(
                    """
                    INSERT INTO offer_term_claims(
                        claim_id, offer_version_id, term_code, value_json,
                        claim_type, source_type, source_reference, source_excerpt,
                        confidence, review_status, content_hash, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_claim_id,
                        revision.offer_version_id,
                        claim_row["term_code"],
                        claim_row["value_json"],
                        claim_row["claim_type"],
                        claim_row["source_type"],
                        claim_row["source_reference"],
                        claim_row["source_excerpt"],
                        claim_row["confidence"],
                        claim_row["review_status"],
                        claim_row["content_hash"],
                        now,
                    ),
                )
            resolution_rows = connection.execute(
                "SELECT * FROM offer_term_resolutions WHERE offer_version_id = ?",
                (current_id,),
            ).fetchall()
            for resolution_row in resolution_rows:
                old_selected = str(resolution_row["selected_claim_id"])
                connection.execute(
                    """
                    INSERT INTO offer_term_resolutions(
                        offer_version_id, term_code, selected_claim_id,
                        resolution_status, user_note, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        revision.offer_version_id,
                        resolution_row["term_code"],
                        claim_id_map.get(old_selected, ""),
                        resolution_row["resolution_status"],
                        resolution_row["user_note"],
                        now,
                    ),
                )
        return revision

    def _resolved_claims_from_connection(
        self,
        connection: sqlite3.Connection,
        offer_version_id: str,
    ) -> dict[str, OfferTermClaim]:
        rows = connection.execute(
            """
            SELECT claim.* FROM offer_term_resolutions AS resolution
            JOIN offer_term_claims AS claim
              ON claim.claim_id = resolution.selected_claim_id
            WHERE resolution.offer_version_id = ?
              AND resolution.resolution_status = ?
              AND claim.review_status = ?
            ORDER BY resolution.term_code
            """,
            (
                offer_version_id.strip(),
                OfferResolutionStatus.CONFIRMED.value,
                OfferReviewStatus.USER_CONFIRMED.value,
            ),
        ).fetchall()
        return {
            str(row["term_code"]): self._claim_from_row(row)
            for row in rows
        }

    def resolved_claims(self, offer_version_id: str) -> dict[str, OfferTermClaim]:
        with self._connection() as connection:
            return self._resolved_claims_from_connection(
                connection,
                offer_version_id,
            )

    def save_scenario(
        self,
        offer_version_id: str,
        assumptions: dict[str, Any],
        *,
        actor: str = "user",
    ) -> OfferScenario:
        if actor.strip().casefold() != "user":
            raise ValueError("只有用户可以保存Offer决策假设")
        now = utc_now_iso()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            version_row = connection.execute(
                "SELECT status FROM offer_versions WHERE offer_version_id = ?",
                (offer_version_id.strip(),),
            ).fetchone()
            if version_row is None:
                raise ValueError("Offer版本不存在")
            if str(version_row["status"]) != OfferVersionStatus.USER_CONFIRMED.value:
                raise ValueError("只有已确认Offer版本可以保存决策假设")
            next_version = int(
                connection.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM offer_scenarios WHERE offer_version_id = ?",
                    (offer_version_id.strip(),),
                ).fetchone()[0]
            ) + 1
            scenario = OfferScenario(
                scenario_id=f"offer_scenario_{uuid4().hex}",
                offer_version_id=offer_version_id.strip(),
                version=next_version,
                assumptions=dict(assumptions),
                created_at=now,
                updated_at=now,
            ).with_fingerprint()
            scenario.validate()
            connection.execute(
                """
                UPDATE offer_scenarios SET status = ?, updated_at = ?
                WHERE offer_version_id = ? AND status = ?
                """,
                (
                    OfferScenarioStatus.SUPERSEDED.value,
                    now,
                    offer_version_id.strip(),
                    OfferScenarioStatus.ACTIVE.value,
                ),
            )
            connection.execute(
                """
                INSERT INTO offer_scenarios(
                    scenario_id, offer_version_id, version, payload_json,
                    fingerprint, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scenario.scenario_id,
                    scenario.offer_version_id,
                    scenario.version,
                    json.dumps(scenario.assumptions, ensure_ascii=False, sort_keys=True),
                    scenario.fingerprint,
                    scenario.status.value,
                    scenario.created_at,
                    scenario.updated_at,
                ),
            )
        return scenario

    @staticmethod
    def _scenario_from_row(row: sqlite3.Row) -> OfferScenario:
        scenario = OfferScenario(
            scenario_id=str(row["scenario_id"]),
            offer_version_id=str(row["offer_version_id"]),
            version=int(row["version"]),
            assumptions=json.loads(str(row["payload_json"])),
            fingerprint=str(row["fingerprint"]),
            status=OfferScenarioStatus(str(row["status"])),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        scenario.validate()
        return scenario

    def get_scenario(self, scenario_id: str) -> OfferScenario | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM offer_scenarios WHERE scenario_id = ?",
                (scenario_id.strip(),),
            ).fetchone()
        return self._scenario_from_row(row) if row is not None else None

    def active_scenario(self, offer_version_id: str) -> OfferScenario | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM offer_scenarios
                WHERE offer_version_id = ? AND status = ?
                ORDER BY version DESC LIMIT 1
                """,
                (offer_version_id.strip(), OfferScenarioStatus.ACTIVE.value),
            ).fetchone()
        return self._scenario_from_row(row) if row is not None else None

    def save_preferences(
        self,
        preferences: OfferDecisionPreferences,
        *,
        actor: str = "user",
    ) -> OfferDecisionPreferences:
        if actor.strip().casefold() != "user":
            raise ValueError("只有用户可以保存Offer比较偏好")
        normalized = preferences.with_fingerprint()
        normalized.validate()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            next_version = int(
                connection.execute(
                    """
                    SELECT COALESCE(MAX(version), 0)
                    FROM offer_decision_preferences WHERE profile_id = ?
                    """,
                    (normalized.profile_id,),
                ).fetchone()[0]
            ) + 1
            normalized = replace(
                normalized,
                version=next_version,
                preference_id=(normalized.preference_id or f"offer_pref_{uuid4().hex}"),
                fingerprint="",
            ).with_fingerprint()
            connection.execute(
                """
                UPDATE offer_decision_preferences SET status = ?, updated_at = ?
                WHERE profile_id = ? AND status = ?
                """,
                (
                    OfferScenarioStatus.SUPERSEDED.value,
                    normalized.updated_at,
                    normalized.profile_id,
                    OfferScenarioStatus.ACTIVE.value,
                ),
            )
            connection.execute(
                """
                INSERT INTO offer_decision_preferences(
                    preference_id, profile_id, version, payload_json,
                    fingerprint, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized.preference_id,
                    normalized.profile_id,
                    normalized.version,
                    json.dumps(normalized.semantic_payload(), ensure_ascii=False, sort_keys=True),
                    normalized.fingerprint,
                    normalized.status.value,
                    normalized.created_at,
                    normalized.updated_at,
                ),
            )
        return normalized

    @staticmethod
    def _preferences_from_row(row: sqlite3.Row) -> OfferDecisionPreferences:
        payload = json.loads(str(row["payload_json"]))
        weights = payload.get("weights", {})
        preferences = OfferDecisionPreferences(
            preference_id=str(row["preference_id"]),
            profile_id=str(row["profile_id"]),
            version=int(row["version"]),
            compensation_weight=int(weights.get("compensation", 0)),
            workload_weight=int(weights.get("workload", 0)),
            commute_weight=int(weights.get("commute", 0)),
            growth_weight=int(weights.get("growth", 0)),
            risk_weight=int(weights.get("risk", 0)),
            minimum_annual_cash_minor=int(payload.get("minimumAnnualCashMinor", 0)),
            maximum_weekly_hours=float(payload.get("maximumWeeklyHours", 0)),
            maximum_one_way_commute_minutes=float(
                payload.get("maximumOneWayCommuteMinutes", 0)
            ),
            fingerprint=str(row["fingerprint"]),
            status=OfferScenarioStatus(str(row["status"])),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
        preferences.validate()
        return preferences

    def get_preferences(self, preference_id: str) -> OfferDecisionPreferences | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM offer_decision_preferences
                WHERE preference_id = ?
                """,
                (preference_id.strip(),),
            ).fetchone()
        return self._preferences_from_row(row) if row is not None else None

    def active_preferences(
        self,
        profile_id: str = "primary",
    ) -> OfferDecisionPreferences | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM offer_decision_preferences
                WHERE profile_id = ? AND status = ?
                ORDER BY version DESC LIMIT 1
                """,
                (profile_id.strip() or "primary", OfferScenarioStatus.ACTIVE.value),
            ).fetchone()
        return self._preferences_from_row(row) if row is not None else None


class OfferDecisionService:
    """Deterministic Offer calculations and uncertainty-aware comparison."""

    def __init__(self, repository: OfferDecisionRepository) -> None:
        self.repository = repository

    @staticmethod
    def _rounded(value: Decimal) -> int:
        return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    @staticmethod
    def _range_metric(
        code: str,
        value: tuple[int | float, int | float] | None,
        *,
        unit: str,
        formula_id: str,
        refs: Sequence[str] = (),
        missing: Sequence[str] = (),
        partial_value: Any = None,
    ) -> OfferMetric:
        if value is not None:
            metric = OfferMetric(
                code=code,
                value={"min": value[0], "max": value[1]},
                unit=unit,
                state="complete",
                formula_id=formula_id,
                input_refs=tuple(refs),
            )
        elif partial_value is not None:
            metric = OfferMetric(
                code=code,
                value=partial_value,
                unit=unit,
                state="partial",
                formula_id=formula_id,
                input_refs=tuple(refs),
                missing_inputs=tuple(missing),
            )
        else:
            metric = OfferMetric(
                code=code,
                unit=unit,
                state="unknown",
                formula_id=formula_id,
                input_refs=tuple(refs),
                missing_inputs=tuple(missing),
            )
        metric.validate()
        return metric

    def calculate(
        self,
        offer_version_id: str,
        *,
        scenario_id: str = "",
    ) -> OfferCalculation:
        terms_snapshot = self.repository.calculation_terms_snapshot(
            offer_version_id
        )
        version = terms_snapshot.version
        if version.status is not OfferVersionStatus.USER_CONFIRMED:
            raise ValueError("只有用户确认的Offer版本可以进入决策计算")
        current_terms_fingerprint = terms_snapshot.current_terms_fingerprint
        if version.terms_fingerprint != current_terms_fingerprint:
            raise ValueError("Offer确认后的条款数据已发生变化，请停止计算并恢复可信版本")
        scenario = (
            self.repository.get_scenario(scenario_id)
            if scenario_id
            else self.repository.active_scenario(offer_version_id)
        )
        if scenario is not None and scenario.offer_version_id != offer_version_id:
            raise ValueError("Offer情景不属于当前Offer版本")
        facts_by_code = terms_snapshot.resolved_claims
        facts = {code: claim.value for code, claim in facts_by_code.items()}
        fact_provenance = {
            code: {
                "claimId": claim.claim_id,
                "claimType": claim.claim_type.value,
                "sourceType": claim.source_type.value,
                "sourceReference": claim.source_reference,
                "confidence": claim.confidence,
                "knowledgeKind": "source_claim",
            }
            for code, claim in facts_by_code.items()
        }
        assumptions = dict(scenario.assumptions) if scenario else {}
        scenario_fingerprint = scenario.fingerprint if scenario else semantic_fingerprint({})
        input_fingerprint = semantic_fingerprint(
            {
                "offerFingerprint": version.terms_fingerprint,
                "scenarioFingerprint": scenario_fingerprint,
                "calculationPolicyVersion": CALCULATION_POLICY_VERSION,
            }
        )

        def refs(*codes: str) -> list[str]:
            return [facts_by_code[code].claim_id for code in codes if code in facts_by_code]

        def assumption_refs(*codes: str) -> list[str]:
            if scenario is None:
                return []
            return [
                f"scenario:{scenario.scenario_id}:{code}"
                for code in codes
                if code in assumptions
            ]

        missing: set[str] = set()
        currency = str(facts.get("currency", "")).strip().upper()
        if not currency:
            missing.add("currency")

        annual_base: int | None = None
        base_amount = facts.get("base_salary_amount_minor")
        base_period = facts.get("base_salary_period")
        base_missing: list[str] = []
        if base_amount is None:
            base_missing.append("base_salary_amount_minor")
        if base_period is None:
            base_missing.append("base_salary_period")
        if not base_missing:
            if base_period == "year":
                annual_base = int(base_amount)
            elif facts.get("guaranteed_salary_months") is None:
                base_missing.append("guaranteed_salary_months")
            else:
                annual_base = self._rounded(
                    Decimal(int(base_amount))
                    * Decimal(str(facts["guaranteed_salary_months"]))
                )
        missing.update(base_missing)
        metrics: dict[str, OfferMetric] = {}
        metrics["annual_base_cash_minor"] = self._range_metric(
            "annual_base_cash_minor",
            (annual_base, annual_base) if annual_base is not None else None,
            unit=f"{currency or 'unknown'}_minor",
            formula_id="annual_base_v1",
            refs=refs(
                "base_salary_amount_minor",
                "base_salary_period",
                "guaranteed_salary_months",
            ),
            missing=base_missing,
        )

        allowance = facts.get("annual_allowance_minor")
        bonus_min = facts.get("variable_bonus_min_minor")
        bonus_max = facts.get("variable_bonus_max_minor")
        signing = facts.get("signing_bonus_minor")
        cash_missing = [
            code
            for code, value in (
                ("annual_allowance_minor", allowance),
                ("variable_bonus_min_minor", bonus_min),
                ("variable_bonus_max_minor", bonus_max),
                ("signing_bonus_minor", signing),
            )
            if value is None
        ]
        if bonus_min is not None and bonus_max is not None and bonus_min > bonus_max:
            raise ValueError("Offer浮动奖金下限不能高于上限")
        missing.update(cash_missing)
        recurring_range: tuple[int, int] | None = None
        first_year_range: tuple[int, int] | None = None
        bonus_factor: Decimal | None = None
        bonus_assumption_missing: list[str] = []
        if bonus_min is not None or bonus_max is not None:
            if bonus_min == 0 and bonus_max == 0:
                bonus_factor = Decimal(0)
            elif "bonus_realization_bps" in assumptions:
                bonus_factor = Decimal(
                    str(assumptions["bonus_realization_bps"])
                ) / Decimal(10_000)
            else:
                bonus_assumption_missing.append("bonus_realization_bps")
                missing.add("bonus_realization_bps")
        if (
            annual_base is not None
            and allowance is not None
            and bonus_min is not None
            and bonus_max is not None
            and bonus_factor is not None
        ):
            recurring_range = (
                annual_base + int(allowance) + self._rounded(Decimal(int(bonus_min)) * bonus_factor),
                annual_base + int(allowance) + self._rounded(Decimal(int(bonus_max)) * bonus_factor),
            )
            if signing is not None:
                first_year_range = (
                    recurring_range[0] + int(signing),
                    recurring_range[1] + int(signing),
                )
        known_min = annual_base or 0
        known_max = annual_base or 0
        if allowance is not None:
            known_min += int(allowance)
            known_max += int(allowance)
        if bonus_min is not None and bonus_factor is not None:
            known_min += self._rounded(Decimal(int(bonus_min)) * bonus_factor)
        if bonus_max is not None and bonus_factor is not None:
            known_max += self._rounded(Decimal(int(bonus_max)) * bonus_factor)
        if signing is not None:
            known_min += int(signing)
            known_max += int(signing)
        cash_refs = refs(
            "base_salary_amount_minor",
            "base_salary_period",
            "guaranteed_salary_months",
            "annual_allowance_minor",
            "variable_bonus_min_minor",
            "variable_bonus_max_minor",
            "signing_bonus_minor",
        ) + assumption_refs("bonus_realization_bps")
        metrics["annual_expected_recurring_cash_range_minor"] = self._range_metric(
            "annual_expected_recurring_cash_range_minor",
            recurring_range,
            unit=f"{currency or 'unknown'}_minor",
            formula_id="annual_recurring_cash_v1",
            refs=cash_refs,
            missing=[*base_missing, *cash_missing[:3], *bonus_assumption_missing],
            partial_value=(
                {"knownMin": known_min - (int(signing) if signing is not None else 0),
                 "knownMax": known_max - (int(signing) if signing is not None else 0)}
                if annual_base is not None
                else None
            ),
        )
        metrics["first_year_expected_cash_range_minor"] = self._range_metric(
            "first_year_expected_cash_range_minor",
            first_year_range,
            unit=f"{currency or 'unknown'}_minor",
            formula_id="first_year_cash_v1",
            refs=cash_refs,
            missing=[*base_missing, *cash_missing, *bonus_assumption_missing],
            partial_value=(
                {"knownMin": known_min, "knownMax": known_max}
                if annual_base is not None
                else None
            ),
        )

        equity = facts.get("equity_annual_reference_minor")
        equity_missing: list[str] = []
        if equity is None:
            missing.add("equity_annual_reference_minor")
            equity_missing.append("equity_annual_reference_minor")
        adjusted_equity: int | None = None
        if equity is not None:
            if equity == 0:
                adjusted_equity = 0
            elif "equity_haircut_bps" not in assumptions:
                missing.add("equity_haircut_bps")
                equity_missing.append("equity_haircut_bps")
            else:
                haircut = Decimal(
                    str(assumptions["equity_haircut_bps"])
                ) / Decimal(10_000)
                adjusted_equity = self._rounded(
                    Decimal(int(equity)) * (Decimal(1) - haircut)
                )
        metrics["annual_equity_reference_minor"] = self._range_metric(
            "annual_equity_reference_minor",
            (adjusted_equity, adjusted_equity) if adjusted_equity is not None else None,
            unit=f"{currency or 'unknown'}_minor",
            formula_id="equity_reference_v1",
            refs=refs("equity_annual_reference_minor") + assumption_refs("equity_haircut_bps"),
            missing=equity_missing,
        )

        weekly_min = assumptions.get("expected_weekly_hours_min", facts.get("weekly_hours_min"))
        weekly_max = assumptions.get("expected_weekly_hours_max", facts.get("weekly_hours_max"))
        working_weeks = assumptions.get("working_weeks_per_year")
        work_missing = []
        if weekly_min is None:
            work_missing.append("expected_weekly_hours_min")
        if weekly_max is None:
            work_missing.append("expected_weekly_hours_max")
        if working_weeks is None:
            work_missing.append("working_weeks_per_year")
        if weekly_min is not None and weekly_max is not None and weekly_min > weekly_max:
            raise ValueError("预计每周工时下限不能高于上限")
        work_range: tuple[float, float] | None = None
        if not work_missing:
            work_range = (
                round(float(weekly_min) * float(working_weeks), 2),
                round(float(weekly_max) * float(working_weeks), 2),
            )
        missing.update(work_missing)
        metrics["annual_work_hours_range"] = self._range_metric(
            "annual_work_hours_range",
            work_range,
            unit="hours",
            formula_id="annual_work_hours_v1",
            refs=(
                assumption_refs(
                    "expected_weekly_hours_min",
                    "expected_weekly_hours_max",
                    "working_weeks_per_year",
                )
                + refs("weekly_hours_min", "weekly_hours_max")
            ),
            missing=work_missing,
        )

        commute_min = assumptions.get("one_way_commute_minutes_min")
        commute_max = assumptions.get("one_way_commute_minutes_max")
        office_days = assumptions.get("office_days_per_week", facts.get("office_days_per_week"))
        commute_missing = []
        for code, value in (
            ("one_way_commute_minutes_min", commute_min),
            ("one_way_commute_minutes_max", commute_max),
            ("office_days_per_week", office_days),
            ("working_weeks_per_year", working_weeks),
        ):
            if value is None:
                commute_missing.append(code)
        commute_range: tuple[float, float] | None = None
        if not commute_missing:
            commute_range = (
                round(float(commute_min) * 2 * float(office_days) * float(working_weeks) / 60, 2),
                round(float(commute_max) * 2 * float(office_days) * float(working_weeks) / 60, 2),
            )
        missing.update(commute_missing)
        metrics["annual_commute_hours_range"] = self._range_metric(
            "annual_commute_hours_range",
            commute_range,
            unit="hours",
            formula_id="annual_commute_hours_v1",
            refs=(
                assumption_refs(
                    "one_way_commute_minutes_min",
                    "one_way_commute_minutes_max",
                    "office_days_per_week",
                    "working_weeks_per_year",
                )
                + refs("office_days_per_week")
            ),
            missing=commute_missing,
        )
        burden_range: tuple[float, float] | None = None
        if work_range is not None and commute_range is not None:
            burden_range = (
                round(work_range[0] + commute_range[0], 2),
                round(work_range[1] + commute_range[1], 2),
            )
        metrics["annual_time_burden_hours_range"] = self._range_metric(
            "annual_time_burden_hours_range",
            burden_range,
            unit="hours",
            formula_id="annual_time_burden_v1",
            refs=[
                *metrics["annual_work_hours_range"].input_refs,
                *metrics["annual_commute_hours_range"].input_refs,
            ],
            missing=[*work_missing, *commute_missing],
        )
        hourly_range: tuple[int, int] | None = None
        if recurring_range is not None and burden_range is not None and burden_range[0] > 0:
            hourly_range = (
                self._rounded(Decimal(recurring_range[0]) / Decimal(str(burden_range[1]))),
                self._rounded(Decimal(recurring_range[1]) / Decimal(str(burden_range[0]))),
            )
        metrics["effective_hourly_recurring_cash_range_minor"] = self._range_metric(
            "effective_hourly_recurring_cash_range_minor",
            hourly_range,
            unit=f"{currency or 'unknown'}_minor_per_hour",
            formula_id="effective_hourly_cash_v1",
            refs=[
                *metrics["annual_expected_recurring_cash_range_minor"].input_refs,
                *metrics["annual_time_burden_hours_range"].input_refs,
            ],
            missing=[
                *metrics["annual_expected_recurring_cash_range_minor"].missing_inputs,
                *metrics["annual_time_burden_hours_range"].missing_inputs,
            ],
        )
        commute_cost = assumptions.get("monthly_commute_cost_minor")
        metrics["monthly_commute_cost_minor"] = self._range_metric(
            "monthly_commute_cost_minor",
            (int(commute_cost), int(commute_cost)) if commute_cost is not None else None,
            unit=f"{currency or 'unknown'}_minor",
            formula_id="user_commute_cost_v1",
            refs=assumption_refs("monthly_commute_cost_minor"),
            missing=[] if commute_cost is not None else ["monthly_commute_cost_minor"],
        )

        return OfferCalculation(
            offer_version_id=offer_version_id,
            offer_fingerprint=version.terms_fingerprint,
            scenario_id=scenario.scenario_id if scenario else "",
            scenario_fingerprint=scenario_fingerprint,
            input_fingerprint=input_fingerprint,
            currency=currency,
            metrics=metrics,
            confirmed_facts=facts,
            fact_provenance=fact_provenance,
            user_assumptions=assumptions,
            missing_terms=tuple(sorted(missing)),
            calculation_policy_version=CALCULATION_POLICY_VERSION,
        )

    @staticmethod
    def _midpoint(metric: OfferMetric) -> float | None:
        if metric.state != "complete" or not isinstance(metric.value, dict):
            return None
        return (float(metric.value["min"]) + float(metric.value["max"])) / 2

    @staticmethod
    def _relative_scores(values: dict[str, float], *, lower_is_better: bool) -> dict[str, float]:
        if not values:
            return {}
        low = min(values.values())
        high = max(values.values())
        if high == low:
            return {key: 50.0 for key in values}
        return {
            key: round(
                100
                * ((high - value) if lower_is_better else (value - low))
                / (high - low),
                2,
            )
            for key, value in values.items()
        }

    def compare(
        self,
        offer_version_ids: Sequence[str],
        preferences: OfferDecisionPreferences,
        *,
        scenario_ids: dict[str, str] | None = None,
        inferences: Sequence[OfferInference] = (),
    ) -> dict[str, Any]:
        normalized_ids = list(dict.fromkeys(value.strip() for value in offer_version_ids if value.strip()))
        if not normalized_ids:
            raise ValueError("至少需要一个Offer版本进行比较")
        preferences.validate()
        calculations = {
            version_id: self.calculate(
                version_id,
                scenario_id=(scenario_ids or {}).get(version_id, ""),
            )
            for version_id in normalized_ids
        }
        currencies = {item.currency for item in calculations.values() if item.currency}
        same_currency = len(currencies) == 1 and len(currencies) == len(
            {item.currency for item in calculations.values()}
        )
        valid_inferences: dict[tuple[str, str], OfferInference] = {}
        stale_inferences: list[dict[str, str]] = []
        for inference in inferences:
            inference.validate()
            calculation = calculations.get(inference.offer_version_id)
            if calculation is None:
                raise ValueError("模型推断引用了比较集合之外的Offer")
            if inference.input_fingerprint != calculation.input_fingerprint:
                stale_inferences.append(
                    {
                        "offerVersionId": inference.offer_version_id,
                        "dimension": inference.dimension,
                    }
                )
                continue
            valid_inferences[(inference.offer_version_id, inference.dimension)] = inference

        raw_values: dict[str, dict[str, float]] = {
            "compensation": {},
            "workload": {},
            "commute": {},
        }
        for version_id, calculation in calculations.items():
            compensation = self._midpoint(
                calculation.metrics["first_year_expected_cash_range_minor"]
            )
            workload = self._midpoint(calculation.metrics["annual_work_hours_range"])
            commute = self._midpoint(calculation.metrics["annual_commute_hours_range"])
            if compensation is not None and same_currency:
                raw_values["compensation"][version_id] = compensation
            if workload is not None:
                raw_values["workload"][version_id] = workload
            if commute is not None:
                raw_values["commute"][version_id] = commute
        scores = {
            "compensation": self._relative_scores(
                raw_values["compensation"], lower_is_better=False
            ),
            "workload": self._relative_scores(
                raw_values["workload"], lower_is_better=True
            ),
            "commute": self._relative_scores(
                raw_values["commute"], lower_is_better=True
            ),
        }
        items: list[dict[str, Any]] = []
        weights = preferences.weights()
        for version_id, calculation in calculations.items():
            dimension_scores: dict[str, float | None] = {
                "compensation": scores["compensation"].get(version_id),
                "workload": scores["workload"].get(version_id),
                "commute": scores["commute"].get(version_id),
                "growth": (
                    float(valid_inferences[(version_id, "growth")].score)
                    if (version_id, "growth") in valid_inferences
                    else None
                ),
                "risk": (
                    float(valid_inferences[(version_id, "risk")].score)
                    if (version_id, "risk") in valid_inferences
                    else None
                ),
            }
            known_weight = sum(
                weights[dimension]
                for dimension, score in dimension_scores.items()
                if score is not None
            )
            weighted_known = sum(
                weights[dimension] * float(score)
                for dimension, score in dimension_scores.items()
                if score is not None
            )
            unknown_weight = 100 - known_weight
            score_low = round(weighted_known / 100, 2)
            score_high = round((weighted_known + unknown_weight * 100) / 100, 2)
            overall_score = score_low if unknown_weight == 0 else None
            cash_metric = calculation.metrics["annual_expected_recurring_cash_range_minor"]
            work_metric = calculation.metrics["annual_work_hours_range"]
            commute_metric = calculation.metrics["annual_commute_hours_range"]
            effective_weekly_hours_max = calculation.user_assumptions.get(
                "expected_weekly_hours_max",
                calculation.confirmed_facts.get("weekly_hours_max"),
            )
            hard_constraints = {
                "minimumAnnualCash": (
                    "unknown"
                    if cash_metric.state != "complete"
                    else (
                        "pass"
                        if int(cash_metric.value["min"])
                        >= preferences.minimum_annual_cash_minor
                        else "fail"
                    )
                ),
                "maximumWeeklyHours": (
                    "not_configured"
                    if not preferences.maximum_weekly_hours
                    else (
                        "unknown"
                        if effective_weekly_hours_max is None
                        else (
                            "pass"
                            if float(effective_weekly_hours_max)
                            <= preferences.maximum_weekly_hours
                            else "fail"
                        )
                    )
                ),
                "maximumOneWayCommute": (
                    "not_configured"
                    if not preferences.maximum_one_way_commute_minutes
                    else (
                        "unknown"
                        if "one_way_commute_minutes_max" not in calculation.user_assumptions
                        else (
                            "pass"
                            if float(calculation.user_assumptions["one_way_commute_minutes_max"])
                            <= preferences.maximum_one_way_commute_minutes
                            else "fail"
                        )
                    )
                ),
            }
            items.append(
                {
                    "offerVersionId": version_id,
                    "calculationInputFingerprint": calculation.input_fingerprint,
                    "currency": calculation.currency,
                    "dimensionScores": dimension_scores,
                    "knownWeight": known_weight,
                    "unknownWeight": unknown_weight,
                    "scoreRange": {"min": score_low, "max": score_high},
                    "overallScore": overall_score,
                    "hardConstraints": hard_constraints,
                    "criticalUnknowns": list(calculation.missing_terms),
                    "sourceKinds": {
                        "compensation": "system_calculation",
                        "workload": "system_calculation",
                        "commute": "system_calculation",
                        "growth": "model_inference" if dimension_scores["growth"] is not None else "unknown",
                        "risk": "model_inference" if dimension_scores["risk"] is not None else "unknown",
                    },
                }
            )
        exact = all(item["overallScore"] is not None for item in items)
        ranking = (
            [
                item["offerVersionId"]
                for item in sorted(items, key=lambda row: (-float(row["overallScore"]), row["offerVersionId"]))
            ]
            if exact
            else []
        )
        provable_leaders = [
            item["offerVersionId"]
            for item in items
            if all(
                item["scoreRange"]["min"] > other["scoreRange"]["max"]
                for other in items
                if other is not item
            )
        ]
        comparison_material = {
            "policy": COMPARISON_POLICY_VERSION,
            "preferences": preferences.fingerprint or semantic_fingerprint(preferences.semantic_payload()),
            "calculations": sorted(
                calculation.input_fingerprint for calculation in calculations.values()
            ),
            "inferences": sorted(
                [
                    {
                        "offerVersionId": inference.offer_version_id,
                        "dimension": inference.dimension,
                        "score": inference.score,
                        "statement": inference.statement,
                        "inputFingerprint": inference.input_fingerprint,
                        "evidenceRefs": list(inference.evidence_refs),
                    }
                    for inference in valid_inferences.values()
                ],
                key=lambda item: (item["offerVersionId"], item["dimension"]),
            ),
        }
        return {
            "contractVersion": "1.0",
            "comparisonPolicyVersion": COMPARISON_POLICY_VERSION,
            "comparisonFingerprint": semantic_fingerprint(comparison_material),
            "preferenceFingerprint": comparison_material["preferences"],
            "rankingState": "complete" if exact else "partial",
            "ranking": ranking,
            "provableLeaders": provable_leaders,
            "sameCurrency": same_currency,
            "currencies": sorted(currencies),
            "items": items,
            "staleInferences": stale_inferences,
            "knowledgeSeparation": {
                "authoritativeTerms": "source_claim",
                "scenarioInputs": "user_assumption",
                "cashTimeAndCommute": "system_calculation",
                "growthAndRisk": "model_inference",
            },
            "unknownValuesTreatedAsZero": False,
            "liveExternalWritesEnabled": False,
        }
