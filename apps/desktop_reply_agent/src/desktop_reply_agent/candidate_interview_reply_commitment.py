from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any

from .candidate_interview_schedule_models import CandidateInterviewEvent
from .candidate_interview_schedule_repository import (
    CandidateInterviewScheduleRepository,
)
from .candidate_interview_scheduling_service import (
    CandidateInterviewSchedulingService,
)
from .candidate_location_repository import CandidateLocationRepository


INTERVIEW_REPLY_COMMITMENT_SCHEMA_VERSION = 1


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _utc_now_iso() -> str:
    from datetime import timezone

    return datetime.now(timezone.utc).isoformat()


class CandidateInterviewReplyCommitmentService:
    """Saga boundary from a saved user policy to reply and calendar state."""

    def __init__(
        self,
        database_path: Path | str,
        *,
        schedule_repository: CandidateInterviewScheduleRepository,
        location_repository: CandidateLocationRepository,
        scheduling_service: CandidateInterviewSchedulingService | None = None,
        profile_id: str = "primary",
    ) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.schedule_repository = schedule_repository
        self.location_repository = location_repository
        self.scheduling_service = (
            scheduling_service or CandidateInterviewSchedulingService()
        )
        self.profile_id = profile_id.strip() or "primary"
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _ensure_schema(self) -> None:
        with self._connect() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version not in {0, INTERVIEW_REPLY_COMMITMENT_SCHEMA_VERSION}:
                raise RuntimeError("面试回复承诺数据库版本不兼容")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS candidate_interview_reply_commitments (
                    reply_id TEXT PRIMARY KEY,
                    opportunity_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    trigger_message_fingerprint TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    event_revision INTEGER NOT NULL,
                    policy_fingerprint TEXT NOT NULL,
                    reply_text TEXT NOT NULL,
                    reply_sha256 TEXT NOT NULL,
                    state TEXT NOT NULL,
                    platform_confirmation_ref TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidate_interview_reply_events (
                    event_id TEXT PRIMARY KEY,
                    reply_id TEXT NOT NULL,
                    event_kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS trg_candidate_interview_reply_events_no_update
                BEFORE UPDATE ON candidate_interview_reply_events
                BEGIN SELECT RAISE(ABORT, 'interview reply events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS trg_candidate_interview_reply_events_no_delete
                BEFORE DELETE ON candidate_interview_reply_events
                BEGIN SELECT RAISE(ABORT, 'interview reply events are append-only'); END;
                """
            )
            connection.execute(
                f"PRAGMA user_version = {INTERVIEW_REPLY_COMMITMENT_SCHEMA_VERSION}"
            )

    @staticmethod
    def _event(
        connection: sqlite3.Connection,
        reply_id: str,
        event_kind: str,
        payload: dict[str, Any],
    ) -> None:
        from uuid import uuid4

        connection.execute(
            """
            INSERT INTO candidate_interview_reply_events(
                event_id, reply_id, event_kind, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                "interview_reply_event_" + uuid4().hex,
                reply_id,
                event_kind,
                _canonical_json(payload),
                _utc_now_iso(),
            ),
        )

    def _preference(self):  # type: ignore[no-untyped-def]
        return self.location_repository.get_recruitment_process_preference(
            self.profile_id
        )

    def _matching_event(
        self,
        *,
        opportunity_id: str,
        conversation_id: str,
        message_fingerprint: str,
    ) -> CandidateInterviewEvent | None:
        matches = [
            event
            for event in self.schedule_repository.list_interview_events(
                opportunity_id=opportunity_id,
            )
            if event.confirmation_status == "pending_confirmation"
            and event.proposed_by == "hr"
            and event.source_conversation_id == conversation_id
            and event.source_message_fingerprint == message_fingerprint
        ]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _reply_text(event: CandidateInterviewEvent) -> str:
        starts = datetime.fromisoformat(event.starts_at.replace("Z", "+00:00"))
        period = (
            "上午" if starts.hour < 12 else "下午" if starts.hour < 18 else "晚上"
        )
        hour = starts.hour
        if period in {"下午", "晚上"} and hour > 12:
            hour -= 12
        clock = f"{hour}点" + (f"{starts.minute}分" if starts.minute else "")
        time_text = f"{starts.month}月{starts.day}日{period}{clock}"
        if event.attendance_mode == "online":
            return f"好的，{time_text}可以，我会准时参加线上面试。"
        return f"好的，{time_text}可以，我会按时到场。"

    def prepare_schedule_reply(
        self,
        *,
        reply_id: str,
        opportunity_id: str,
        conversation_id: str,
        message_fingerprint: str,
    ) -> dict[str, object]:
        preference = self._preference()
        if preference is None:
            return {"ready": False, "blocker": "interview_policy_missing"}
        event = self._matching_event(
            opportunity_id=opportunity_id,
            conversation_id=conversation_id,
            message_fingerprint=message_fingerprint,
        )
        if event is None:
            return {
                "ready": False,
                "blocker": "exact_interview_event_binding_missing",
            }
        policy_fingerprint = preference.fingerprint()
        decision = self.scheduling_service.evaluate_auto_confirmation(
            event=event,
            preference=preference,
            existing_events=self.schedule_repository.list_interview_events(),
            expected_policy_fingerprint=policy_fingerprint,
        )
        if decision.get("canAutoConfirm") is not True:
            return {
                "ready": False,
                "blocker": "interview_outside_saved_policy",
                "decision": decision,
            }
        reply_text = self._reply_text(event)
        now = _utc_now_iso()
        values = (
            reply_id.strip(),
            opportunity_id.strip(),
            conversation_id.strip(),
            message_fingerprint.strip(),
            event.event_id,
            event.revision,
            policy_fingerprint,
            reply_text,
            sha256(reply_text.encode("utf-8")).hexdigest(),
            "prepared",
            now,
            now,
        )
        with self._connect() as connection:
            existing = connection.execute(
                """
                SELECT * FROM candidate_interview_reply_commitments
                WHERE reply_id = ?
                """,
                (reply_id.strip(),),
            ).fetchone()
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO candidate_interview_reply_commitments(
                        reply_id, opportunity_id, conversation_id,
                        trigger_message_fingerprint, event_id, event_revision,
                        policy_fingerprint, reply_text, reply_sha256, state,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values,
                )
                self._event(
                    connection,
                    reply_id.strip(),
                    "prepared_under_user_policy",
                    {
                        "eventId": event.event_id,
                        "eventRevision": event.revision,
                        "policyFingerprint": policy_fingerprint,
                        "replySha256": values[8],
                        "externalWritePerformed": False,
                    },
                )
            else:
                immutable = (
                    str(existing["opportunity_id"]),
                    str(existing["conversation_id"]),
                    str(existing["trigger_message_fingerprint"]),
                    str(existing["event_id"]),
                    int(existing["event_revision"]),
                    str(existing["policy_fingerprint"]),
                    str(existing["reply_sha256"]),
                )
                if immutable != (
                    values[1],
                    values[2],
                    values[3],
                    values[4],
                    values[5],
                    values[6],
                    values[8],
                ):
                    raise ValueError("面试回复承诺已经绑定到不同事件或策略")
        return {
            "ready": True,
            "replyText": reply_text,
            "eventId": event.event_id,
            "policyFingerprint": policy_fingerprint,
            "decision": decision,
            "externalWritePerformed": False,
        }

    def _commitment(self, reply_id: str) -> sqlite3.Row | None:
        with self._connect() as connection:
            return connection.execute(
                "SELECT * FROM candidate_interview_reply_commitments WHERE reply_id = ?",
                (reply_id.strip(),),
            ).fetchone()

    def revalidate_before_send(self, reply_id: str) -> dict[str, object]:
        row = self._commitment(reply_id)
        if row is None:
            return {"applicable": False, "allowed": True}
        if str(row["state"]) != "prepared":
            return {
                "applicable": True,
                "allowed": False,
                "blocker": "interview_commitment_not_prepared",
            }
        preference = self._preference()
        event = self.schedule_repository.get_interview_event(str(row["event_id"]))
        if preference is None or event is None:
            return {
                "applicable": True,
                "allowed": False,
                "blocker": "interview_policy_or_event_missing",
            }
        decision = self.scheduling_service.evaluate_auto_confirmation(
            event=event,
            preference=preference,
            existing_events=self.schedule_repository.list_interview_events(),
            expected_policy_fingerprint=str(row["policy_fingerprint"]),
        )
        allowed = bool(
            decision.get("canAutoConfirm") is True
            and event.revision == int(row["event_revision"])
        )
        return {
            "applicable": True,
            "allowed": allowed,
            "blocker": "" if allowed else "interview_policy_or_calendar_changed",
            "decision": decision,
        }

    def reconcile_after_platform_confirmation(
        self,
        reply_id: str,
        *,
        platform_confirmation_ref: str,
    ) -> dict[str, object]:
        row = self._commitment(reply_id)
        if row is None:
            return {"applicable": False, "calendarRecorded": False}
        if str(row["state"]) == "calendar_recorded":
            return {"applicable": True, "calendarRecorded": True}
        revalidation = self.revalidate_before_send(reply_id)
        if revalidation.get("allowed") is not True:
            # The platform message is authoritative and must never be retried;
            # leave an explicit reconciliation state for the user.
            self._set_state(
                reply_id,
                "calendar_reconciliation_required",
                platform_confirmation_ref,
                "policy_or_calendar_changed_after_send",
            )
            return {
                "applicable": True,
                "calendarRecorded": False,
                "requiresUser": True,
            }
        event = self.schedule_repository.get_interview_event(str(row["event_id"]))
        assert event is not None
        updated = self.schedule_repository.confirm_interview_event_under_user_policy(
            event.event_id,
            expected_revision=event.revision,
            policy_fingerprint=str(row["policy_fingerprint"]),
            decision=dict(revalidation["decision"]),
        )
        self._set_state(
            reply_id,
            "calendar_recorded",
            platform_confirmation_ref,
            "calendar_confirmed_under_user_policy",
        )
        return {
            "applicable": True,
            "calendarRecorded": True,
            "eventId": updated.event_id,
            "eventRevision": updated.revision,
        }

    def _set_state(
        self,
        reply_id: str,
        state: str,
        platform_confirmation_ref: str,
        event_kind: str,
    ) -> None:
        with self._connect() as connection:
            current = connection.execute(
                """
                SELECT state FROM candidate_interview_reply_commitments
                WHERE reply_id = ?
                """,
                (reply_id.strip(),),
            ).fetchone()
            if current is None:
                return
            connection.execute(
                """
                UPDATE candidate_interview_reply_commitments
                SET state = ?, platform_confirmation_ref = ?, updated_at = ?
                WHERE reply_id = ?
                """,
                (state, platform_confirmation_ref.strip(), _utc_now_iso(), reply_id.strip()),
            )
            self._event(
                connection,
                reply_id.strip(),
                event_kind,
                {
                    "fromState": str(current["state"]),
                    "toState": state,
                    "platformConfirmationRef": platform_confirmation_ref.strip(),
                    "automaticRetryAllowed": False,
                },
            )

    def mark_unknown(self, reply_id: str) -> None:
        if self._commitment(reply_id) is not None:
            self._set_state(reply_id, "unknown", "", "external_outcome_unknown")

