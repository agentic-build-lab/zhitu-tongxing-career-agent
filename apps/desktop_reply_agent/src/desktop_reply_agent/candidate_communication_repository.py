from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
import re
from typing import Any, Iterable
from uuid import uuid4

from .candidate_communication_models import (
    CandidateCommunicationDraft,
    CandidateCommunicationEvent,
    CandidateCommunicationHandoff,
    CandidateCommunicationQueueIntent,
    CandidateCommunicationVersion,
    CandidateLanguageStyleProfile,
    CandidateLanguageStyleSample,
    CommunicationContent,
    CommunicationContextBindings,
    CommunicationQualityAudit,
    QUEUE_CONSEQUENCE,
    canonical_json,
    stable_fingerprint,
)
from .career_store import CareerRepository


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_list(raw: object, *, label: str) -> tuple[str, ...]:
    try:
        value = json.loads(str(raw))
    except (TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"{label}损坏") from exc
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise RuntimeError(f"{label}必须是字符串数组")
    return tuple(value)


def _json_dict(raw: object, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(str(raw))
    except (TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"{label}损坏") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"{label}必须是对象")
    return value


class CandidateCommunicationRepository:
    """Auditable local ledger for candidate-side HR communication drafts."""

    def __init__(self, career_repository: CareerRepository) -> None:
        self.career_repository = career_repository

    @staticmethod
    def _content_from_row(row: object) -> CommunicationContent:
        item = row  # sqlite.Row supports the mapping protocol.
        content = CommunicationContent(
            direct_response=str(item["direct_response"]),  # type: ignore[index]
            related_evidence=_json_list(
                item["related_evidence_json"],  # type: ignore[index]
                label="相关证据",
            ),
            company_connection=str(item["company_connection"]),  # type: ignore[index]
            light_question=str(item["light_question"]),  # type: ignore[index]
            candidate_claim_ids=_json_list(
                item["candidate_claim_ids_json"],  # type: ignore[index]
                label="候选人声明引用",
            ),
            research_evidence_ids=_json_list(
                item["research_evidence_ids_json"],  # type: ignore[index]
                label="企业证据引用",
            ),
            requirement_ids=_json_list(
                item["requirement_ids_json"],  # type: ignore[index]
                label="岗位要求引用",
            ),
            missing_facts=_json_list(
                item["missing_facts_json"],  # type: ignore[index]
                label="缺失事实",
            ),
            pending_hypotheses=_json_list(
                item["pending_hypotheses_json"],  # type: ignore[index]
                label="待核对假设",
            ),
            requirement_handoffs=_json_list(
                item["requirement_handoffs_json"],  # type: ignore[index]
                label="岗位要求交接",
            ),
            learning_handoffs=_json_list(
                item["learning_handoffs_json"],  # type: ignore[index]
                label="学习交接",
            ),
            required_confirmations=_json_list(
                item["required_confirmations_json"],  # type: ignore[index]
                label="本人确认项",
            ),
            confirmed_sensitive_fields=_json_list(
                item["confirmed_sensitive_fields_json"],  # type: ignore[index]
                label="已确认敏感项",
            ),
        )
        content.validate()
        persisted = _json_dict(item["content_json"], label="沟通正文")  # type: ignore[index]
        if persisted != content.to_dict():
            raise RuntimeError("沟通正文结构与投影列不一致")
        if str(item["body_text"]) != content.body_text:  # type: ignore[index]
            raise RuntimeError("沟通正文文本与结构不一致")
        return content

    @staticmethod
    def _bindings_from_row(row: object) -> CommunicationContextBindings:
        item = row
        bindings = CommunicationContextBindings(
            candidate_facts_fingerprint=str(
                item["candidate_facts_fingerprint"]  # type: ignore[index]
            ),
            opportunity_source_fingerprint=str(
                item["opportunity_source_fingerprint"]  # type: ignore[index]
            ),
            requirements_fingerprint=str(
                item["requirements_fingerprint"]  # type: ignore[index]
            ),
            research_evidence_fingerprint=str(
                item["research_evidence_fingerprint"]  # type: ignore[index]
            ),
            style_profile_fingerprint=str(
                item["style_profile_fingerprint"]  # type: ignore[index]
            ),
            inbound_message_fingerprint=str(
                item["inbound_message_fingerprint"]  # type: ignore[index]
            ),
            analysis_context_fingerprint=str(
                item["analysis_context_fingerprint"]  # type: ignore[index]
            ),
        )
        bindings.validate()
        persisted = _json_dict(item["bindings_json"], label="沟通上下文绑定")  # type: ignore[index]
        if persisted != bindings.to_dict():
            raise RuntimeError("沟通上下文绑定结构与投影列不一致")
        return bindings

    @staticmethod
    def _quality_from_row(row: object) -> CommunicationQualityAudit:
        item = _json_dict(row["quality_audit_json"], label="沟通质量审计")  # type: ignore[index]
        audit = CommunicationQualityAudit(
            template_similarity=float(item.get("templateSimilarity", 0)),
            redundancy_score=float(item.get("redundancyScore", 0)),
            excessive_courtesy=item.get("excessiveCourtesy") is True,
            mechanical_bullets=item.get("mechanicalBullets") is True,
            irrelevant_restatement=item.get("irrelevantRestatement") is True,
            naturalness_score=int(item.get("naturalnessScore", 0)),
            matched_template_fingerprint=str(
                item.get("matchedTemplateFingerprint", "")
            ),
            blockers=tuple(map(str, item.get("blockers", []))),
            warnings=tuple(map(str, item.get("warnings", []))),
        )
        audit.validate()
        return audit

    @classmethod
    def _version_from_row(cls, row: object) -> CandidateCommunicationVersion:
        version = CandidateCommunicationVersion(
            version_id=str(row["version_id"]),  # type: ignore[index]
            draft_id=str(row["draft_id"]),  # type: ignore[index]
            version_number=int(row["version_number"]),  # type: ignore[index]
            parent_version_id=str(row["parent_version_id"] or ""),  # type: ignore[index]
            change_kind=str(row["change_kind"]),  # type: ignore[index]
            tone=str(row["tone"]),  # type: ignore[index]
            content=cls._content_from_row(row),
            bindings=cls._bindings_from_row(row),
            quality_audit=cls._quality_from_row(row),
            content_fingerprint=str(row["content_fingerprint"]),  # type: ignore[index]
            created_by=str(row["created_by"]),  # type: ignore[index]
            created_at=str(row["created_at"]),  # type: ignore[index]
        )
        version.validate()
        return version

    @staticmethod
    def _draft_from_row(row: object) -> CandidateCommunicationDraft:
        draft = CandidateCommunicationDraft(
            draft_id=str(row["draft_id"]),  # type: ignore[index]
            profile_id=str(row["profile_id"]),  # type: ignore[index]
            opportunity_id=str(row["opportunity_id"]),  # type: ignore[index]
            conversation_key=str(row["conversation_key"]),  # type: ignore[index]
            inbound_message_id=str(row["inbound_message_id"]),  # type: ignore[index]
            inbound_message_fingerprint=str(
                row["inbound_message_fingerprint"]  # type: ignore[index]
            ),
            inbound_received_at=str(row["inbound_received_at"]),  # type: ignore[index]
            question_category=str(row["question_category"]),  # type: ignore[index]
            communication_kind=str(row["communication_kind"]),  # type: ignore[index]
            status=str(row["status"]),  # type: ignore[index]
            current_version_id=str(row["current_version_id"]),  # type: ignore[index]
            revision=int(row["revision"]),  # type: ignore[index]
            created_at=str(row["created_at"]),  # type: ignore[index]
            updated_at=str(row["updated_at"]),  # type: ignore[index]
        )
        draft.validate()
        return draft

    @staticmethod
    def _version_values(version: CandidateCommunicationVersion) -> tuple[object, ...]:
        content = version.content
        bindings = version.bindings
        return (
            version.version_id,
            version.draft_id,
            version.version_number,
            version.parent_version_id or None,
            version.change_kind,
            version.tone,
            content.direct_response,
            canonical_json(list(content.related_evidence)),
            content.company_connection,
            content.light_question,
            content.body_text,
            canonical_json(list(content.candidate_claim_ids)),
            canonical_json(list(content.research_evidence_ids)),
            canonical_json(list(content.requirement_ids)),
            canonical_json(list(content.missing_facts)),
            canonical_json(list(content.pending_hypotheses)),
            canonical_json(list(content.requirement_handoffs)),
            canonical_json(list(content.learning_handoffs)),
            canonical_json(list(content.required_confirmations)),
            canonical_json(list(content.confirmed_sensitive_fields)),
            canonical_json(content.to_dict()),
            version.content_fingerprint,
            bindings.candidate_facts_fingerprint,
            bindings.opportunity_source_fingerprint,
            bindings.requirements_fingerprint,
            bindings.research_evidence_fingerprint,
            bindings.style_profile_fingerprint,
            bindings.inbound_message_fingerprint,
            bindings.analysis_context_fingerprint,
            canonical_json(bindings.to_dict()),
            canonical_json(version.quality_audit.to_dict()),
            len(version.quality_audit.blockers),
            version.created_by,
            0,
            version.created_at,
        )

    @classmethod
    def _insert_version(cls, connection: object, version: CandidateCommunicationVersion) -> None:
        connection.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO candidate_communication_versions(
                version_id, draft_id, version_number, parent_version_id,
                change_kind, tone, direct_response, related_evidence_json,
                company_connection, light_question, body_text,
                candidate_claim_ids_json, research_evidence_ids_json,
                requirement_ids_json, missing_facts_json,
                pending_hypotheses_json, requirement_handoffs_json,
                learning_handoffs_json, required_confirmations_json,
                confirmed_sensitive_fields_json, content_json,
                content_fingerprint, candidate_facts_fingerprint,
                opportunity_source_fingerprint, requirements_fingerprint,
                research_evidence_fingerprint, style_profile_fingerprint,
                inbound_message_fingerprint, analysis_context_fingerprint,
                bindings_json, quality_audit_json, quality_blocker_count,
                created_by, external_write, created_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            cls._version_values(version),
        )

    @staticmethod
    def _insert_event(connection: object, event: CandidateCommunicationEvent) -> None:
        event.validate()
        connection.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO candidate_communication_events(
                event_id, draft_id, event_sequence, event_type, actor,
                version_id, from_status, to_status, content_fingerprint,
                consequence, external_write, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.draft_id,
                event.event_sequence,
                event.event_type,
                event.actor,
                event.version_id,
                event.from_status,
                event.to_status,
                event.content_fingerprint,
                event.consequence,
                int(event.external_write),
                event.created_at,
            ),
        )

    @staticmethod
    def _insert_handoff(connection: object, handoff: CandidateCommunicationHandoff) -> None:
        handoff.validate()
        connection.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO candidate_communication_handoffs(
                handoff_id, draft_id, handoff_kind,
                source_message_fingerprint, topic, detail, status,
                candidate_fact, external_write, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                handoff.handoff_id,
                handoff.draft_id,
                handoff.handoff_kind,
                handoff.source_message_fingerprint,
                handoff.topic,
                handoff.detail,
                handoff.status,
                int(handoff.candidate_fact),
                int(handoff.external_write),
                handoff.created_at,
            ),
        )

    def create_draft(
        self,
        draft: CandidateCommunicationDraft,
        version: CandidateCommunicationVersion,
        *,
        handoffs: Iterable[CandidateCommunicationHandoff] = (),
    ) -> CandidateCommunicationDraft:
        draft.validate()
        version.validate()
        if version.draft_id != draft.draft_id or version.version_id != draft.current_version_id:
            raise ValueError("首个沟通版本与草稿绑定不一致")
        if version.version_number != 1 or version.parent_version_id:
            raise ValueError("新草稿必须从无父节点的第1版开始")
        if (
            version.bindings.inbound_message_fingerprint
            != draft.inbound_message_fingerprint
        ):
            raise ValueError("HR 消息指纹与草稿绑定不一致")
        handoff_items = tuple(handoffs)
        for handoff in handoff_items:
            if handoff.draft_id != draft.draft_id:
                raise ValueError("沟通交接项绑定了其他草稿")
            handoff.validate()
        with self.career_repository._connection() as connection:
            connection.execute(
                """
                INSERT INTO candidate_communication_drafts(
                    draft_id, profile_id, opportunity_id, conversation_key,
                    inbound_message_id, inbound_message_fingerprint,
                    inbound_received_at, question_category,
                    communication_kind, status, current_version_id,
                    revision, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft.draft_id,
                    draft.profile_id,
                    draft.opportunity_id,
                    draft.conversation_key,
                    draft.inbound_message_id,
                    draft.inbound_message_fingerprint,
                    draft.inbound_received_at,
                    draft.question_category,
                    draft.communication_kind,
                    draft.status,
                    draft.current_version_id,
                    draft.revision,
                    draft.created_at,
                    draft.updated_at,
                ),
            )
            self._insert_version(connection, version)
            for handoff in handoff_items:
                self._insert_handoff(connection, handoff)
            self._insert_event(
                connection,
                CandidateCommunicationEvent(
                    event_id=f"communication_event_{uuid4().hex}",
                    draft_id=draft.draft_id,
                    event_sequence=1,
                    event_type="draft_saved",
                    actor=version.created_by,
                    version_id=version.version_id,
                    from_status="",
                    to_status="local_draft",
                    content_fingerprint=version.content_fingerprint,
                    consequence="草稿仅保存在本地；没有进入执行队列，也没有发送消息。",
                    external_write=False,
                    created_at=version.created_at,
                ),
            )
        return draft

    def get_draft(self, draft_id: str) -> CandidateCommunicationDraft | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_communication_drafts WHERE draft_id = ?",
                (draft_id.strip(),),
            ).fetchone()
        return self._draft_from_row(row) if row is not None else None

    def get_version(self, version_id: str) -> CandidateCommunicationVersion | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_communication_versions WHERE version_id = ?",
                (version_id.strip(),),
            ).fetchone()
        return self._version_from_row(row) if row is not None else None

    def get_current_version(self, draft_id: str) -> CandidateCommunicationVersion | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT version.*
                FROM candidate_communication_drafts AS draft
                JOIN candidate_communication_versions AS version
                  ON version.version_id = draft.current_version_id
                WHERE draft.draft_id = ?
                """,
                (draft_id.strip(),),
            ).fetchone()
        return self._version_from_row(row) if row is not None else None

    def list_versions(self, draft_id: str) -> list[CandidateCommunicationVersion]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_communication_versions
                WHERE draft_id = ? ORDER BY version_number, created_at, rowid
                """,
                (draft_id.strip(),),
            ).fetchall()
        return [self._version_from_row(row) for row in rows]

    def list_conversation_drafts(
        self,
        conversation_key: str,
    ) -> list[CandidateCommunicationDraft]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_communication_drafts
                WHERE conversation_key = ?
                ORDER BY inbound_received_at DESC, created_at DESC, rowid DESC
                """,
                (conversation_key.strip(),),
            ).fetchall()
        return [self._draft_from_row(row) for row in rows]

    def get_latest_for_conversation(
        self,
        conversation_key: str,
    ) -> CandidateCommunicationDraft | None:
        drafts = self.list_conversation_drafts(conversation_key)
        return drafts[0] if drafts else None

    def list_recent_drafts(
        self,
        *,
        profile_id: str = "primary",
        limit: int = 50,
    ) -> list[CandidateCommunicationDraft]:
        normalized_profile = profile_id.strip()
        if not normalized_profile:
            raise ValueError("候选人档案标识不能为空")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("沟通草稿数量上限必须在1到100之间")
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_communication_drafts
                WHERE profile_id = ?
                ORDER BY inbound_received_at DESC, created_at DESC, rowid DESC
                LIMIT ?
                """,
                (normalized_profile, limit),
            ).fetchall()
        return [self._draft_from_row(row) for row in rows]

    def append_version(
        self,
        version: CandidateCommunicationVersion,
        *,
        expected_revision: int,
    ) -> CandidateCommunicationDraft:
        version.validate()
        if version.version_number < 2:
            raise ValueError("追加版本必须从第2版开始")
        event_type = (
            "draft_user_edited"
            if version.change_kind == "user_edit"
            else "draft_regenerated"
        )
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_communication_drafts WHERE draft_id = ?",
                (version.draft_id,),
            ).fetchone()
            if row is None:
                raise ValueError("沟通草稿不存在")
            draft = self._draft_from_row(row)
            if draft.status != "local_draft":
                raise ValueError("已批准入队的沟通草稿不能继续修改")
            if draft.revision != expected_revision:
                raise ValueError("沟通草稿已更新，请刷新后重试")
            current_row = connection.execute(
                "SELECT * FROM candidate_communication_versions WHERE version_id = ?",
                (draft.current_version_id,),
            ).fetchone()
            if current_row is None:
                raise RuntimeError("沟通草稿当前版本不存在")
            current = self._version_from_row(current_row)
            if version.parent_version_id != current.version_id:
                raise ValueError("追加版本必须绑定当前版本")
            if version.version_number != current.version_number + 1:
                raise ValueError("沟通版本号不连续")
            if version.bindings.inbound_message_fingerprint != draft.inbound_message_fingerprint:
                raise ValueError("追加版本的 HR 消息绑定不一致")
            self._insert_version(connection, version)
            cursor = connection.execute(
                """
                UPDATE candidate_communication_drafts
                SET current_version_id = ?, revision = revision + 1,
                    updated_at = ?
                WHERE draft_id = ? AND revision = ? AND status = 'local_draft'
                """,
                (
                    version.version_id,
                    version.created_at,
                    draft.draft_id,
                    expected_revision,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("沟通草稿已更新，请刷新后重试")
            sequence = int(
                connection.execute(
                    """
                    SELECT COALESCE(MAX(event_sequence), 0) + 1
                    FROM candidate_communication_events WHERE draft_id = ?
                    """,
                    (draft.draft_id,),
                ).fetchone()[0]
            )
            self._insert_event(
                connection,
                CandidateCommunicationEvent(
                    event_id=f"communication_event_{uuid4().hex}",
                    draft_id=draft.draft_id,
                    event_sequence=sequence,
                    event_type=event_type,
                    actor=version.created_by,
                    version_id=version.version_id,
                    from_status="local_draft",
                    to_status="local_draft",
                    content_fingerprint=version.content_fingerprint,
                    consequence=(
                        "新版本仅保存在本地；旧版本保留在审计链中，没有发送消息。"
                    ),
                    external_write=False,
                    created_at=version.created_at,
                ),
            )
            refreshed = replace(
                draft,
                current_version_id=version.version_id,
                revision=draft.revision + 1,
                updated_at=version.created_at,
            )
            refreshed.validate()
            return refreshed

    def approve_for_queue(
        self,
        queue_intent: CandidateCommunicationQueueIntent,
        *,
        expected_revision: int,
    ) -> CandidateCommunicationQueueIntent:
        queue_intent.validate()
        now = queue_intent.created_at
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM candidate_communication_drafts WHERE draft_id = ?",
                (queue_intent.draft_id,),
            ).fetchone()
            if row is None:
                raise ValueError("沟通草稿不存在")
            draft = self._draft_from_row(row)
            if draft.status != "local_draft" or draft.revision != expected_revision:
                raise ValueError("沟通草稿状态或 CAS 版本已变化")
            version_row = connection.execute(
                "SELECT * FROM candidate_communication_versions WHERE version_id = ?",
                (draft.current_version_id,),
            ).fetchone()
            if version_row is None:
                raise RuntimeError("沟通草稿当前版本不存在")
            version = self._version_from_row(version_row)
            if queue_intent.version_id != version.version_id:
                raise ValueError("批准入队必须绑定当前草稿版本")
            if queue_intent.content_fingerprint != version.content_fingerprint:
                raise ValueError("批准入队正文指纹不一致")
            bindings = version.bindings
            for expected, current, label in (
                (
                    queue_intent.candidate_facts_fingerprint,
                    bindings.candidate_facts_fingerprint,
                    "候选人事实",
                ),
                (
                    queue_intent.opportunity_source_fingerprint,
                    bindings.opportunity_source_fingerprint,
                    "岗位",
                ),
                (
                    queue_intent.analysis_context_fingerprint,
                    bindings.analysis_context_fingerprint,
                    "分析上下文",
                ),
                (
                    queue_intent.inbound_message_fingerprint,
                    bindings.inbound_message_fingerprint,
                    "HR 消息",
                ),
            ):
                if expected != current:
                    raise ValueError(f"批准入队的{label}指纹不一致")
            if version.quality_audit.blockers:
                raise ValueError("沟通草稿仍有质量阻断项，不能批准入队")
            if version.content.missing_facts:
                raise ValueError("沟通草稿仍有缺失事实，不能批准入队")
            if not set(version.content.required_confirmations).issubset(
                queue_intent.confirmed_sensitive_fields
            ):
                raise ValueError("薪资、时间、联系方式、附件、身份或地点承诺尚未全部由本人确认")
            cursor = connection.execute(
                """
                UPDATE candidate_communication_drafts
                SET status = 'approved_for_queue', revision = revision + 1,
                    updated_at = ?
                WHERE draft_id = ? AND revision = ? AND status = 'local_draft'
                  AND current_version_id = ?
                """,
                (now, draft.draft_id, expected_revision, version.version_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("沟通草稿已更新，请刷新后重试")
            connection.execute(
                """
                INSERT INTO candidate_communication_queue_intents(
                    queue_intent_id, draft_id, version_id, approved_by,
                    status, content_fingerprint,
                    candidate_facts_fingerprint,
                    opportunity_source_fingerprint,
                    analysis_context_fingerprint,
                    inbound_message_fingerprint,
                    confirmed_sensitive_fields_json, consequence,
                    external_write, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    queue_intent.queue_intent_id,
                    queue_intent.draft_id,
                    queue_intent.version_id,
                    queue_intent.approved_by,
                    queue_intent.status,
                    queue_intent.content_fingerprint,
                    queue_intent.candidate_facts_fingerprint,
                    queue_intent.opportunity_source_fingerprint,
                    queue_intent.analysis_context_fingerprint,
                    queue_intent.inbound_message_fingerprint,
                    canonical_json(list(queue_intent.confirmed_sensitive_fields)),
                    queue_intent.consequence,
                    int(queue_intent.external_write),
                    queue_intent.created_at,
                ),
            )
            sequence = int(
                connection.execute(
                    """
                    SELECT COALESCE(MAX(event_sequence), 0) + 1
                    FROM candidate_communication_events WHERE draft_id = ?
                    """,
                    (draft.draft_id,),
                ).fetchone()[0]
            )
            self._insert_event(
                connection,
                CandidateCommunicationEvent(
                    event_id=f"communication_event_{uuid4().hex}",
                    draft_id=draft.draft_id,
                    event_sequence=sequence,
                    event_type="approved_for_queue",
                    actor="user",
                    version_id=version.version_id,
                    from_status="local_draft",
                    to_status="approved_for_queue",
                    content_fingerprint=version.content_fingerprint,
                    consequence=QUEUE_CONSEQUENCE,
                    external_write=False,
                    created_at=now,
                ),
            )
            sample_text = version.content.body_text
            sample_fingerprint = stable_fingerprint({"text": " ".join(sample_text.split())})
            connection.execute(
                """
                INSERT OR IGNORE INTO candidate_language_style_samples(
                    sample_id, profile_id, source_kind, source_reference,
                    sample_text, sample_fingerprint, actor, created_at
                ) VALUES (?, ?, 'approved_history', ?, ?, ?, 'user', ?)
                """,
                (
                    f"style_sample_{uuid4().hex}",
                    draft.profile_id,
                    version.version_id,
                    sample_text,
                    sample_fingerprint,
                    now,
                ),
            )
        return queue_intent

    def get_queue_intent(
        self,
        draft_id: str,
    ) -> CandidateCommunicationQueueIntent | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM candidate_communication_queue_intents
                WHERE draft_id = ?
                """,
                (draft_id.strip(),),
            ).fetchone()
        return self._queue_intent_from_row(row) if row is not None else None

    @staticmethod
    def _queue_intent_from_row(row: object) -> CandidateCommunicationQueueIntent:
        intent = CandidateCommunicationQueueIntent(
            queue_intent_id=str(row["queue_intent_id"]),
            draft_id=str(row["draft_id"]),
            version_id=str(row["version_id"]),
            approved_by=str(row["approved_by"]),
            status=str(row["status"]),
            content_fingerprint=str(row["content_fingerprint"]),
            candidate_facts_fingerprint=str(row["candidate_facts_fingerprint"]),
            opportunity_source_fingerprint=str(
                row["opportunity_source_fingerprint"]
            ),
            analysis_context_fingerprint=str(
                row["analysis_context_fingerprint"]
            ),
            inbound_message_fingerprint=str(row["inbound_message_fingerprint"]),
            confirmed_sensitive_fields=_json_list(
                row["confirmed_sensitive_fields_json"],
                label="已确认敏感项",
            ),
            consequence=str(row["consequence"]),
            external_write=bool(row["external_write"]),
            created_at=str(row["created_at"]),
        )
        intent.validate()
        return intent

    def list_queue_intents(
        self,
        *,
        limit: int = 100,
    ) -> list[CandidateCommunicationQueueIntent]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_communication_queue_intents
                ORDER BY created_at ASC, rowid ASC
                LIMIT ?
                """,
                (max(1, min(int(limit), 1000)),),
            ).fetchall()
        return [self._queue_intent_from_row(row) for row in rows]

    def list_events(self, draft_id: str) -> list[CandidateCommunicationEvent]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_communication_events
                WHERE draft_id = ? ORDER BY event_sequence, created_at, rowid
                """,
                (draft_id.strip(),),
            ).fetchall()
        events: list[CandidateCommunicationEvent] = []
        for row in rows:
            event = CandidateCommunicationEvent(
                event_id=str(row["event_id"]),
                draft_id=str(row["draft_id"]),
                event_sequence=int(row["event_sequence"]),
                event_type=str(row["event_type"]),
                actor=str(row["actor"]),
                version_id=str(row["version_id"]),
                from_status=str(row["from_status"]),
                to_status=str(row["to_status"]),
                content_fingerprint=str(row["content_fingerprint"]),
                consequence=str(row["consequence"]),
                external_write=bool(row["external_write"]),
                created_at=str(row["created_at"]),
            )
            event.validate()
            events.append(event)
        return events

    def list_handoffs(self, draft_id: str) -> list[CandidateCommunicationHandoff]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_communication_handoffs
                WHERE draft_id = ? ORDER BY created_at, handoff_kind, rowid
                """,
                (draft_id.strip(),),
            ).fetchall()
        items: list[CandidateCommunicationHandoff] = []
        for row in rows:
            item = CandidateCommunicationHandoff(
                handoff_id=str(row["handoff_id"]),
                draft_id=str(row["draft_id"]),
                handoff_kind=str(row["handoff_kind"]),
                source_message_fingerprint=str(row["source_message_fingerprint"]),
                topic=str(row["topic"]),
                detail=str(row["detail"]),
                status=str(row["status"]),
                candidate_fact=bool(row["candidate_fact"]),
                external_write=bool(row["external_write"]),
                created_at=str(row["created_at"]),
            )
            item.validate()
            items.append(item)
        return items

    def add_user_style_sample(
        self,
        *,
        profile_id: str,
        sample_text: str,
        actor: str = "user",
    ) -> CandidateLanguageStyleSample:
        normalized = " ".join(sample_text.split())
        sample = CandidateLanguageStyleSample(
            sample_id=f"style_sample_{uuid4().hex}",
            profile_id=profile_id.strip(),
            source_kind="user_provided",
            source_reference="",
            sample_text=normalized,
            sample_fingerprint=stable_fingerprint({"text": normalized}),
            actor=actor,
            created_at=_utc_now(),
        )
        sample.validate()
        with self.career_repository._connection() as connection:
            connection.execute(
                """
                INSERT INTO candidate_language_style_samples(
                    sample_id, profile_id, source_kind, source_reference,
                    sample_text, sample_fingerprint, actor, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sample.sample_id,
                    sample.profile_id,
                    sample.source_kind,
                    sample.source_reference,
                    sample.sample_text,
                    sample.sample_fingerprint,
                    sample.actor,
                    sample.created_at,
                ),
            )
        return sample

    def list_style_samples(
        self,
        profile_id: str,
    ) -> list[CandidateLanguageStyleSample]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM candidate_language_style_samples
                WHERE profile_id = ? ORDER BY created_at, sample_id
                """,
                (profile_id.strip(),),
            ).fetchall()
        samples: list[CandidateLanguageStyleSample] = []
        for row in rows:
            sample = CandidateLanguageStyleSample(
                sample_id=str(row["sample_id"]),
                profile_id=str(row["profile_id"]),
                source_kind=str(row["source_kind"]),
                source_reference=str(row["source_reference"]),
                sample_text=str(row["sample_text"]),
                sample_fingerprint=str(row["sample_fingerprint"]),
                actor=str(row["actor"]),
                created_at=str(row["created_at"]),
            )
            sample.validate()
            samples.append(sample)
        return samples

    def build_style_profile(
        self,
        profile_id: str = "primary",
    ) -> CandidateLanguageStyleProfile:
        samples = self.list_style_samples(profile_id)
        texts = [sample.sample_text for sample in samples]
        sample_count = len(texts)
        average_length = (
            round(sum(map(len, texts)) / sample_count) if sample_count else 180
        )
        greeting_rate = (
            sum(text.startswith(("您好", "你好", "Hi", "Hello")) for text in texts)
            / sample_count
            if sample_count
            else 1.0
        )
        sentence_lengths: list[int] = []
        for text in texts:
            sentence_lengths.extend(
                len(part.strip())
                for part in re.split(r"[。！？!?；;\n]+", text)
                if part.strip()
            )
        average_sentence_length = (
            round(sum(sentence_lengths) / len(sentence_lengths))
            if sentence_lengths
            else 32
        )
        bullet_rate = (
            sum(bool(re.search(r"(?m)^\s*(?:[-*•]|\d+[.)、])\s*", text)) for text in texts)
            / sample_count
            if sample_count
            else 0.0
        )
        technical_markers = ("架构", "接口", "数据", "模型", "性能", "测试", "系统")
        technical_hits = sum(
            sum(marker in text for marker in technical_markers) for text in texts
        )
        professional_level = (
            "technical"
            if technical_hits >= max(2, sample_count)
            else "professional"
            if average_sentence_length >= 20
            else "plain"
        )
        payload = {
            "profileId": profile_id,
            "sampleFingerprints": [sample.sample_fingerprint for sample in samples],
            "sampleCount": sample_count,
            "averageLength": average_length,
            "greetingRate": round(greeting_rate, 6),
            "averageSentenceLength": average_sentence_length,
            "professionalLevel": professional_level,
            "bulletRate": round(bullet_rate, 6),
        }
        profile = CandidateLanguageStyleProfile(
            profile_id=profile_id,
            sample_count=sample_count,
            average_length=average_length,
            greeting_rate=greeting_rate,
            average_sentence_length=average_sentence_length,
            professional_level=professional_level,
            bullet_rate=bullet_rate,
            fingerprint=stable_fingerprint(payload),
        )
        profile.validate()
        return profile

    def approved_body_templates(self, *, limit: int = 200) -> list[str]:
        bounded = max(1, min(int(limit), 500))
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT version.body_text
                FROM candidate_communication_queue_intents AS queue
                JOIN candidate_communication_versions AS version
                  ON version.version_id = queue.version_id
                ORDER BY queue.created_at DESC, queue.rowid DESC
                LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        return [str(row[0]) for row in rows]

    def audit_projection(self, draft_id: str) -> dict[str, Any]:
        draft = self.get_draft(draft_id)
        if draft is None:
            raise ValueError("沟通草稿不存在")
        version = self.get_current_version(draft_id)
        if version is None:
            raise RuntimeError("沟通草稿当前版本不存在")
        queue = self.get_queue_intent(draft_id)
        return {
            "draft": {
                "draftId": draft.draft_id,
                "status": draft.status,
                "revision": draft.revision,
                "conversationKey": draft.conversation_key,
                "inboundMessageId": draft.inbound_message_id,
                "questionCategory": draft.question_category,
            },
            "version": {
                "versionId": version.version_id,
                "versionNumber": version.version_number,
                "changeKind": version.change_kind,
                "tone": version.tone,
                "content": version.content.to_dict(),
                "contentFingerprint": version.content_fingerprint,
                "bindings": version.bindings.to_dict(),
                "qualityAudit": version.quality_audit.to_dict(),
            },
            "queue": (
                {
                    "queueIntentId": queue.queue_intent_id,
                    "status": queue.status,
                    "consequence": queue.consequence,
                    "externalWrite": queue.external_write,
                }
                if queue is not None
                else None
            ),
            "handoffs": [
                {
                    "handoffId": item.handoff_id,
                    "kind": item.handoff_kind,
                    "topic": item.topic,
                    "detail": item.detail,
                    "status": item.status,
                    "candidateFact": item.candidate_fact,
                    "externalWrite": item.external_write,
                }
                for item in self.list_handoffs(draft_id)
            ],
            "events": [
                {
                    "sequence": event.event_sequence,
                    "type": event.event_type,
                    "actor": event.actor,
                    "consequence": event.consequence,
                    "externalWrite": event.external_write,
                }
                for event in self.list_events(draft_id)
            ],
            "externalWrite": False,
        }
