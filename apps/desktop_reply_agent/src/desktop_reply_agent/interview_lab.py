from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime
from hashlib import sha256
import json
import re
import sqlite3
from typing import Any, Mapping, Protocol
from uuid import uuid4

from .candidate_evidence import CandidateEvidenceService
from .career_models import (
    job_requirements_fingerprint,
    opportunity_assessment_fingerprint,
    opportunity_source_fingerprint,
    research_evidence_fingerprint,
    utc_now_iso,
)
from .career_store import CareerRepository
from .interview_models import (
    INTERVIEW_DIFFICULTIES,
    INTERVIEW_SCORE_WEIGHTS,
    InterviewContextBindings,
    InterviewEvaluation,
    InterviewQuestion,
    InterviewReasonerSelection,
    InterviewSession,
    InterviewSessionReport,
    InterviewTurn,
    calculate_interview_score,
    evaluations_fingerprint,
)
from .payload_limits import validate_structured_payload


INTERVIEW_TABLES = frozenset(
    {
        "interview_sessions",
        "interview_questions",
        "interview_turns",
        "interview_evaluations",
        "interview_session_reports",
    }
)


class InterviewReasoner(Protocol):
    """Provider-neutral structured reasoning contract.

    Implementations may call DeepSeek, Zhipu, Codex, or a deterministic fake.
    Persistence and validation always remain in ``InterviewLabService``.
    """

    def generate_question_set(
        self,
        *,
        context: dict[str, Any],
        request: dict[str, Any],
        model: str,
    ) -> dict[str, Any]: ...

    def generate_candidate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        model: str,
    ) -> dict[str, Any]: ...

    def evaluate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        answer: dict[str, Any],
        model: str,
    ) -> dict[str, Any]: ...

    def ground_candidate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        draft: dict[str, Any],
        audit: dict[str, Any],
        model: str,
    ) -> dict[str, Any]: ...

    def generate_session_report(
        self,
        *,
        context: dict[str, Any],
        session: dict[str, Any],
        evaluations: list[dict[str, Any]],
        model: str,
    ) -> dict[str, Any]: ...


class InterviewLabRepository:
    """Persistence boundary over the career database's schema-v10 tables."""

    def __init__(self, career_repository: CareerRepository) -> None:
        self.career_repository = career_repository
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        try:
            with self.career_repository._connection() as connection:
                rows = connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
        except sqlite3.Error as exc:
            raise RuntimeError("无法读取面试实验室数据库结构") from exc
        present = {str(row["name"]) for row in rows}
        missing = sorted(INTERVIEW_TABLES - present)
        if missing:
            raise RuntimeError(
                "面试实验室数据库尚未升级到v10，缺少数据表："
                + "、".join(missing)
            )

    @staticmethod
    def _encoded(payload: dict[str, Any]) -> str:
        validate_structured_payload(payload, label="面试实验室数据")
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _session_from_row(row: sqlite3.Row) -> InterviewSession:
        return InterviewSession.from_dict(json.loads(row["payload_json"]))

    @staticmethod
    def _question_from_row(row: sqlite3.Row) -> InterviewQuestion:
        return InterviewQuestion.from_dict(json.loads(row["payload_json"]))

    @staticmethod
    def _turn_from_row(row: sqlite3.Row) -> InterviewTurn:
        return InterviewTurn.from_dict(json.loads(row["payload_json"]))

    @staticmethod
    def _evaluation_from_row(row: sqlite3.Row) -> InterviewEvaluation:
        return InterviewEvaluation.from_dict(json.loads(row["payload_json"]))

    @staticmethod
    def _report_from_row(row: sqlite3.Row) -> InterviewSessionReport:
        return InterviewSessionReport.from_dict(json.loads(row["payload_json"]))

    def create_session(self, session: InterviewSession) -> None:
        session.validate()
        with self.career_repository._connection() as connection:
            connection.execute(
                """
                INSERT INTO interview_sessions(
                    session_id, opportunity_id, mode, status, revision,
                    payload_json, created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session.session_id,
                    session.opportunity_id,
                    session.mode,
                    session.status,
                    session.revision,
                    self._encoded(session.to_dict()),
                    session.created_at,
                    session.updated_at,
                    session.completed_at,
                ),
            )

    def get_session(self, session_id: str) -> InterviewSession | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM interview_sessions WHERE session_id = ?",
                (session_id.strip(),),
            ).fetchone()
        return self._session_from_row(row) if row is not None else None

    def list_sessions(self, opportunity_id: str = "") -> list[InterviewSession]:
        values: tuple[object, ...] = ()
        where = ""
        if opportunity_id.strip():
            where = " WHERE opportunity_id = ?"
            values = (opportunity_id.strip(),)
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM interview_sessions{where}
                ORDER BY updated_at DESC, session_id
                """,
                values,
            ).fetchall()
        return [self._session_from_row(row) for row in rows]

    @staticmethod
    def _update_session_row(
        connection: sqlite3.Connection,
        session: InterviewSession,
        *,
        expected_revision: int,
    ) -> None:
        updated = connection.execute(
            """
            UPDATE interview_sessions
            SET status = ?, revision = ?, payload_json = ?,
                updated_at = ?, completed_at = ?
            WHERE session_id = ? AND revision = ?
            """,
            (
                session.status,
                session.revision,
                InterviewLabRepository._encoded(session.to_dict()),
                session.updated_at,
                session.completed_at,
                session.session_id,
                expected_revision,
            ),
        )
        if updated.rowcount != 1:
            raise RuntimeError("面试会话已被其他操作更新，请刷新后重试")

    def update_session(
        self,
        session: InterviewSession,
        *,
        expected_revision: int,
    ) -> None:
        session.validate()
        if session.revision != expected_revision + 1:
            raise ValueError("面试会话更新后版本必须恰好增加1")
        with self.career_repository._connection() as connection:
            self._update_session_row(
                connection,
                session,
                expected_revision=expected_revision,
            )

    def insert_questions(
        self,
        session: InterviewSession,
        questions: list[InterviewQuestion],
        *,
        expected_revision: int,
    ) -> None:
        session.validate()
        if session.revision != expected_revision + 1:
            raise ValueError("写入题库后会话版本必须恰好增加1")
        for question in questions:
            question.validate()
            if question.session_id != session.session_id:
                raise ValueError("题目不能写入其他面试会话")
        with self.career_repository._connection() as connection:
            existing = connection.execute(
                "SELECT COUNT(*) AS count FROM interview_questions WHERE session_id = ?",
                (session.session_id,),
            ).fetchone()
            if existing is not None and int(existing["count"]) > 0:
                raise ValueError("当前面试会话已经生成题库，不能重复覆盖")
            self._update_session_row(
                connection,
                session,
                expected_revision=expected_revision,
            )
            connection.executemany(
                """
                INSERT INTO interview_questions(
                    question_id, session_id, ordinal, parent_question_id,
                    payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        question.question_id,
                        question.session_id,
                        question.ordinal,
                        question.parent_question_id,
                        self._encoded(question.to_dict()),
                        question.created_at,
                    )
                    for question in questions
                ],
            )

    def list_questions(self, session_id: str) -> list[InterviewQuestion]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM interview_questions
                WHERE session_id = ? ORDER BY ordinal, question_id
                """,
                (session_id.strip(),),
            ).fetchall()
        return [self._question_from_row(row) for row in rows]

    def get_question(self, question_id: str) -> InterviewQuestion | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM interview_questions WHERE question_id = ?",
                (question_id.strip(),),
            ).fetchone()
        return self._question_from_row(row) if row is not None else None

    def add_turn(
        self,
        session: InterviewSession,
        turn: InterviewTurn,
        *,
        expected_revision: int,
    ) -> None:
        session.validate()
        turn.validate()
        if session.revision != expected_revision + 1:
            raise ValueError("写入回答后会话版本必须恰好增加1")
        if turn.session_id != session.session_id:
            raise ValueError("回答不能写入其他面试会话")
        with self.career_repository._connection() as connection:
            question = connection.execute(
                """
                SELECT 1 FROM interview_questions
                WHERE question_id = ? AND session_id = ?
                """,
                (turn.question_id, turn.session_id),
            ).fetchone()
            if question is None:
                raise ValueError("回答关联的面试题不存在")
            self._update_session_row(
                connection,
                session,
                expected_revision=expected_revision,
            )
            payload = turn.to_dict()
            connection.execute(
                """
                INSERT INTO interview_turns(
                    turn_id, session_id, question_id, sequence, speaker,
                    content_hash, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    turn.turn_id,
                    turn.session_id,
                    turn.question_id,
                    turn.sequence,
                    turn.speaker,
                    payload["content_hash"],
                    self._encoded(payload),
                    turn.created_at,
                ),
            )

    def list_turns(self, session_id: str) -> list[InterviewTurn]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM interview_turns
                WHERE session_id = ? ORDER BY sequence, turn_id
                """,
                (session_id.strip(),),
            ).fetchall()
        return [self._turn_from_row(row) for row in rows]

    def get_turn(self, turn_id: str) -> InterviewTurn | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM interview_turns WHERE turn_id = ?",
                (turn_id.strip(),),
            ).fetchone()
        return self._turn_from_row(row) if row is not None else None

    def save_evaluation(
        self,
        session: InterviewSession,
        evaluation: InterviewEvaluation,
        *,
        expected_revision: int,
    ) -> None:
        session.validate()
        evaluation.validate()
        if session.revision != expected_revision + 1:
            raise ValueError("写入评分后会话版本必须恰好增加1")
        if evaluation.session_id != session.session_id:
            raise ValueError("评分不能写入其他面试会话")
        with self.career_repository._connection() as connection:
            answer = connection.execute(
                """
                SELECT question_id FROM interview_turns
                WHERE turn_id = ? AND session_id = ?
                """,
                (evaluation.answer_turn_id, evaluation.session_id),
            ).fetchone()
            if answer is None or str(answer["question_id"]) != evaluation.question_id:
                raise ValueError("评分关联的回答或题目不一致")
            self._update_session_row(
                connection,
                session,
                expected_revision=expected_revision,
            )
            connection.execute(
                """
                INSERT INTO interview_evaluations(
                    evaluation_id, session_id, question_id, answer_turn_id,
                    total_score, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evaluation.evaluation_id,
                    evaluation.session_id,
                    evaluation.question_id,
                    evaluation.answer_turn_id,
                    evaluation.total_score,
                    self._encoded(evaluation.to_dict()),
                    evaluation.created_at,
                ),
            )

    def list_evaluations(self, session_id: str) -> list[InterviewEvaluation]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM interview_evaluations
                WHERE session_id = ? ORDER BY created_at, evaluation_id
                """,
                (session_id.strip(),),
            ).fetchall()
        return [self._evaluation_from_row(row) for row in rows]

    def get_evaluation_for_answer(
        self,
        answer_turn_id: str,
    ) -> InterviewEvaluation | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM interview_evaluations WHERE answer_turn_id = ?
                """,
                (answer_turn_id.strip(),),
            ).fetchone()
        return self._evaluation_from_row(row) if row is not None else None

    def save_report(
        self,
        session: InterviewSession,
        report: InterviewSessionReport,
        *,
        expected_revision: int,
    ) -> None:
        session.validate()
        report.validate()
        if session.revision != expected_revision + 1:
            raise ValueError("完成复盘后会话版本必须恰好增加1")
        if report.session_id != session.session_id:
            raise ValueError("复盘不能写入其他面试会话")
        with self.career_repository._connection() as connection:
            self._update_session_row(
                connection,
                session,
                expected_revision=expected_revision,
            )
            connection.execute(
                """
                INSERT INTO interview_session_reports(
                    report_id, session_id, evaluations_fingerprint,
                    payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    report.report_id,
                    report.session_id,
                    report.evaluations_fingerprint,
                    self._encoded(report.to_dict()),
                    report.created_at,
                ),
            )

    def get_report(self, session_id: str) -> InterviewSessionReport | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM interview_session_reports WHERE session_id = ?
                """,
                (session_id.strip(),),
            ).fetchone()
        return self._report_from_row(row) if row is not None else None


class InterviewContextBuilder:
    """Build a minimal interview context from confirmed facts and sourced job data."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    @staticmethod
    def _latest_relevant_stage_event(events: list[object]) -> str:
        latest_value = ""
        latest_time: datetime | None = None
        for event in events:
            event_type = str(getattr(event, "event_type", "")).casefold().strip()
            if not (
                event_type == "status_changed"
                or event_type.startswith("interview")
                or event_type.startswith("written_test")
            ):
                continue
            raw = str(getattr(event, "occurred_at", "")).strip()
            try:
                parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            if latest_time is None or parsed > latest_time:
                latest_time = parsed
                latest_value = raw
        return latest_value

    def build(self, opportunity_id: str, *, session_purpose: str) -> dict[str, Any]:
        opportunity = self.repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise ValueError("岗位不存在，无法建立面试上下文")
        requirements = sorted(
            self.repository.list_job_requirements(opportunity.opportunity_id),
            key=lambda item: item.requirement_id,
        )
        research = self.repository.list_research_evidence_context(
            opportunity.opportunity_id
        )
        assessment = self.repository.get_assessment(opportunity.opportunity_id)
        snapshot = CandidateEvidenceService(self.repository).confirmed_snapshot(
            purpose="interview"
        )
        claims: list[dict[str, Any]] = []
        for raw in snapshot.get("claims", []):
            if not isinstance(raw, dict):
                continue
            claims.append({key: value for key, value in raw.items() if key != "sourceRef"})
        events = self.repository.list_events(opportunity.opportunity_id)
        stage_baseline = (
            self._latest_relevant_stage_event(events)
            if session_purpose == "actual_interview"
            else ""
        )
        bindings = InterviewContextBindings(
            interview_evidence_fingerprint=str(snapshot.get("fingerprint", "")),
            opportunity_source_fingerprint=opportunity_source_fingerprint(opportunity),
            requirements_fingerprint=job_requirements_fingerprint(requirements),
            research_evidence_fingerprint=research_evidence_fingerprint(research),
            assessment_fingerprint=opportunity_assessment_fingerprint(assessment),
            stage_baseline=stage_baseline,
        )
        bindings.validate()
        context = {
            "contractVersion": "1.0",
            "candidateFactsPolicy": (
                "候选人回答只能使用candidateFacts中的已确认面试用途声明；"
                "资料不足时必须保留占位说明，不得补写经历。"
            ),
            "candidateFacts": {
                "purpose": "interview",
                "fingerprint": snapshot.get("fingerprint", ""),
                "claimCount": len(claims),
                "claims": claims,
            },
            # Deliberately exclude CandidateProfile, raw documents, direct identity,
            # recruiter details, local source paths, and private constraints.
            "opportunity": {
                "opportunityId": opportunity.opportunity_id,
                "companyName": opportunity.company_name,
                "jobTitle": opportunity.job_title,
                "city": opportunity.city,
                "salaryText": opportunity.salary_text,
                "employmentType": opportunity.employment_type,
                "jdText": opportunity.jd_text,
                "roleResponsibilities": opportunity.role_responsibilities,
                "interviewFormat": opportunity.interview_format,
                "writtenTest": opportunity.written_test,
                "interviewDifficulty": opportunity.interview_difficulty,
                "interviewTopics": opportunity.interview_topics,
            },
            "jobRequirements": [asdict(item) for item in requirements],
            "researchEvidence": [asdict(item) for item in research],
            # The assessment may have been derived from legacy profile fields.
            # Bind its semantics for freshness, but never expose its candidate
            # judgments to an interview role as if they were confirmed facts.
            "assessmentAvailable": assessment is not None,
            "stageEvents": (
                [asdict(item) for item in events]
                if session_purpose == "actual_interview"
                else []
            ),
            "validReferences": {
                "candidateClaimIds": sorted(
                    str(item.get("claimId", ""))
                    for item in claims
                    if str(item.get("claimId", "")).strip()
                ),
                "requirementIds": [item.requirement_id for item in requirements],
                "researchEvidenceIds": [item.evidence_id for item in research],
            },
            "bindings": bindings.to_dict(),
        }
        validate_structured_payload(context, label="面试上下文")
        return context


class InterviewLabService:
    def __init__(
        self,
        career_repository: CareerRepository,
        *,
        reasoners: Mapping[str, InterviewReasoner] | None = None,
    ) -> None:
        self.career_repository = career_repository
        self.repository = InterviewLabRepository(career_repository)
        self.context_builder = InterviewContextBuilder(career_repository)
        self.reasoners = dict(reasoners or {})

    @staticmethod
    def _strings(value: object, label: str) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError(f"{label}必须是列表")
        return list(
            dict.fromkeys(str(item).strip() for item in value if str(item).strip())
        )

    @staticmethod
    def _selection(value: InterviewReasonerSelection | dict[str, Any]) -> InterviewReasonerSelection:
        if isinstance(value, InterviewReasonerSelection):
            value.validate()
            return value
        if isinstance(value, dict):
            return InterviewReasonerSelection.from_dict(value)
        raise ValueError("面试推理器配置无效")

    def _reasoner(self, selection: InterviewReasonerSelection) -> InterviewReasoner:
        reasoner = self.reasoners.get(selection.provider)
        if reasoner is None:
            raise RuntimeError(
                f"尚未注入{selection.provider}面试推理器；当前操作没有调用任何模型"
            )
        return reasoner

    @staticmethod
    def _bindings_from_context(context: dict[str, Any]) -> InterviewContextBindings:
        raw = context.get("bindings")
        if not isinstance(raw, dict):
            raise ValueError("面试上下文缺少事实绑定")
        return InterviewContextBindings.from_dict(raw)

    @staticmethod
    def _required_candidate_speaker(mode: str) -> str:
        if mode in {"user_practice", "hr_assessment"}:
            return "user_candidate"
        if mode == "ai_demonstration":
            return "ai_candidate"
        raise ValueError("面试会话模式无效")

    @staticmethod
    def _finding_is_disclosed_hypothesis(
        finding: dict[str, Any],
        *,
        question_text: str,
    ) -> bool:
        if str(finding.get("state", "")).strip() != "pending_confirmation":
            return False
        excerpt = str(finding.get("excerpt", "")).casefold()
        note = str(finding.get("note", "")).casefold()
        strong_markers = (
            "如果",
            "假设",
            "可考虑",
            "并非我的实际经历",
            "未声称亲历",
            "通用设计思路",
            "通用建议",
            "未来方案",
            "需根据",
            "需要根据",
            "需验证",
            "需要验证",
            "按业务基线",
        )
        if any(marker in excerpt for marker in strong_markers):
            return True
        normalized_question = question_text.casefold()
        past_markers = (
            "你当时",
            "当时怎么",
            "亲自负责",
            "做过",
            "经历过",
            "项目中如何",
            "事故中如何",
        )
        hypothetical_question = (
            any(
                marker in normalized_question
                for marker in (
                    "假设",
                    "如果",
                    "你会",
                    "会怎样",
                    "会如何",
                )
            )
            or (
                any(
                    marker in normalized_question
                    for marker in ("如何", "怎么")
                )
                and not any(
                    marker in normalized_question
                    for marker in past_markers
                )
            )
        )
        if not hypothetical_question:
            return False
        soft_markers = (
            "我会",
            "可以",
            "可通过",
            "比如",
            "建议",
            "应该",
            "应当",
            "需要",
            "按业务",
        )
        if any(marker in excerpt for marker in soft_markers):
            return True
        return any(
            marker in note
            for marker in (
                "合理推断",
                "合理建议",
                "通用方案",
                "未来方案",
                "未声称亲历",
            )
        )

    @staticmethod
    def _model_context(
        context: dict[str, Any],
        session: InterviewSession,
    ) -> dict[str, Any]:
        projected = deepcopy(context)
        projected["interviewSessionPolicy"] = {
            "mode": session.mode,
            "sessionPurpose": session.session_purpose,
            "reportAudience": (
                "hr" if session.mode == "hr_assessment" else "candidate"
            ),
            "humanDecisionRequired": session.mode == "hr_assessment",
            "automatedHiringDecisionAllowed": False,
            "protectedAttributeInferenceAllowed": False,
        }
        return projected

    @staticmethod
    def _candidate_claims_by_id(
        context: dict[str, Any],
    ) -> dict[str, str]:
        candidate_facts = context.get("candidateFacts", {})
        raw_claims = (
            candidate_facts.get("claims", [])
            if isinstance(candidate_facts, dict)
            else []
        )
        return {
            str(item.get("claimId", "")).strip(): str(
                item.get("statement", "")
            ).strip()
            for item in raw_claims
            if isinstance(item, dict)
            and str(item.get("claimId", "")).strip()
            and str(item.get("statement", "")).strip()
        }

    @staticmethod
    def _company_context_text(context: dict[str, Any]) -> str:
        fragments: list[str] = []
        for key in ("jobRequirements", "researchEvidence"):
            raw_items = context.get(key, [])
            if not isinstance(raw_items, list):
                continue
            for item in raw_items:
                if isinstance(item, dict):
                    fragments.extend(str(value) for value in item.values())
        opportunity = context.get("opportunity", {})
        if isinstance(opportunity, dict):
            fragments.extend(str(value) for value in opportunity.values())
        return " ".join(fragments)

    @classmethod
    def _grounded_answer_fallback(
        cls,
        *,
        context: dict[str, Any],
        used_claim_ids: list[str],
    ) -> str:
        claims = cls._candidate_claims_by_id(context)
        statements = [
            claims[claim_id]
            for claim_id in used_claim_ids
            if claim_id in claims
        ][:2]
        if statements:
            facts = "；".join(
                (
                    ("我" + statement[len("候选人") :])
                    if statement.startswith("候选人")
                    else statement
                ).rstrip("。；")
                for statement in statements
            )
            return (
                f"根据我目前已确认的项目资料，我能准确确认的是：{facts}。"
                "关于您追问的具体实现、参数、故障过程或结果，现有资料没有记录到"
                "足以让我可靠复述的程度，我不想补写未确认的信息。"
                "如果这是正式面试，我会先核对原始项目记录，再给出准确说明。"
            )
        return (
            "这项经历不在我目前已确认的资料中，我不能把通用做法说成自己的亲历。"
            "如果讨论的是解决思路，我可以在明确标注为假设方案的前提下分析；"
            "如果需要项目事实，我会先核对原始记录再回答。"
        )

    @classmethod
    def _unbound_concrete_literals(
        cls,
        *,
        answer: str,
        context: dict[str, Any],
        question: dict[str, Any],
    ) -> list[str]:
        claims = cls._candidate_claims_by_id(context)
        allowed_text = (
            " ".join(claims.values())
            + " "
            + cls._company_context_text(context)
            + " "
            + str(question.get("question_text", question.get("questionText", "")))
        ).casefold()
        numeric_pattern = r"(?<![A-Za-z0-9_])\d+(?:\.\d+)?(?![A-Za-z0-9_])"
        latin_pattern = r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_.+#/-]{2,}"
        allowed_numeric_literals = {
            value.casefold()
            for value in re.findall(numeric_pattern, allowed_text)
        }
        allowed_latin_literals = {
            value.casefold().rstrip("_.+/-")
            for value in re.findall(latin_pattern, allowed_text)
        }
        numeric_literals = {
            value.casefold()
            for value in re.findall(numeric_pattern, answer)
        }
        latin_literals = {
            value.casefold().rstrip("_.+/-")
            for value in re.findall(latin_pattern, answer)
        }
        harmless = {
            "api",
            "cli",
            "crud",
            "id",
            "ui",
            "url",
            "web",
        }
        return sorted(
            {
                *(
                    literal
                    for literal in numeric_literals
                    if literal not in allowed_numeric_literals
                ),
                *(
                    literal
                    for literal in latin_literals
                    if literal not in harmless
                    and literal not in allowed_latin_literals
                ),
            }
        )

    @classmethod
    def _has_unbound_concrete_literals(
        cls,
        *,
        answer: str,
        context: dict[str, Any],
        question: dict[str, Any],
    ) -> bool:
        return bool(
            cls._unbound_concrete_literals(
                answer=answer,
                context=context,
                question=question,
            )
        )

    @staticmethod
    def _requirement_coverage(
        context: dict[str, Any],
        questions: list[InterviewQuestion],
        turns: list[InterviewTurn],
        evaluations: list[InterviewEvaluation],
        *,
        required_speaker: str,
    ) -> dict[str, Any]:
        raw_requirements = context.get("jobRequirements", [])
        requirements = [
            item for item in raw_requirements if isinstance(item, dict)
        ] if isinstance(raw_requirements, list) else []
        evaluations_by_turn = {
            item.answer_turn_id: item for item in evaluations
        }
        items: list[dict[str, Any]] = []
        for requirement in requirements:
            requirement_id = str(requirement.get("requirement_id", "")).strip()
            linked_questions = [
                question
                for question in questions
                if requirement_id in question.requirement_refs
            ]
            linked_question_ids = [item.question_id for item in linked_questions]
            linked_turns = [
                turn
                for turn in turns
                if turn.question_id in linked_question_ids
                and turn.speaker == required_speaker
            ]
            linked_evaluations = [
                evaluations_by_turn[turn.turn_id]
                for turn in linked_turns
                if turn.turn_id in evaluations_by_turn
            ]
            if not linked_questions:
                coverage_state = "not_tested"
            elif len(linked_evaluations) < len(linked_questions):
                coverage_state = "partial"
            else:
                has_unverified_evidence = any(
                    evaluation.pending_confirmation_claims
                    or any(
                        str(finding.get("state", ""))
                        in {"pending_confirmation", "conflicts"}
                        for finding in evaluation.evidence_findings
                    )
                    for evaluation in linked_evaluations
                )
                coverage_state = (
                    "unverified" if has_unverified_evidence else "covered"
                )
            candidate_claim_ids = list(
                dict.fromkeys(
                    [
                        *(
                            claim_id
                            for item in linked_questions
                            for claim_id in item.candidate_claim_refs
                        ),
                        *(claim_id for item in linked_turns for claim_id in item.used_claim_ids),
                        *(
                            str(claim_id)
                            for evaluation in linked_evaluations
                            for finding in evaluation.evidence_findings
                            for claim_id in finding.get("claimIds", [])
                            if str(claim_id).strip()
                        ),
                    ]
                )
            )
            evidence_gaps = list(
                dict.fromkeys(
                    point
                    for evaluation in linked_evaluations
                    for point in [
                        *evaluation.missing_points,
                        *evaluation.pending_confirmation_claims,
                    ]
                    if point.strip()
                )
            )
            items.append(
                {
                    "requirementId": requirement_id,
                    "canonicalName": str(requirement.get("canonical_name", "")).strip(),
                    "requirementText": str(requirement.get("requirement_text", "")).strip(),
                    "category": str(requirement.get("category", "")).strip(),
                    "importance": str(requirement.get("importance", "unknown")).strip(),
                    "coverageState": coverage_state,
                    "questionIds": linked_question_ids,
                    "answerTurnIds": [item.turn_id for item in linked_turns],
                    "candidateClaimIds": candidate_claim_ids,
                    "evidenceGaps": evidence_gaps,
                    "needsHumanVerification": coverage_state in {
                        "partial",
                        "unverified",
                        "not_tested",
                    },
                }
            )

        addressed = [item for item in items if item["coverageState"] != "not_tested"]
        fully_evaluated = [
            item
            for item in items
            if item["coverageState"] in {"covered", "unverified"}
        ]
        required_items = [item for item in items if item["importance"] == "required"]
        required_addressed = [
            item for item in required_items if item["coverageState"] != "not_tested"
        ]

        def rate(numerator: int, denominator: int) -> int:
            return round(numerator * 100 / denominator) if denominator else 0

        return {
            "totalRequirements": len(items),
            "addressedRequirements": len(addressed),
            "fullyEvaluatedRequirements": len(fully_evaluated),
            "coverageRate": rate(len(addressed), len(items)),
            "requiredRequirements": len(required_items),
            "requiredAddressedRequirements": len(required_addressed),
            "requiredCoverageRate": rate(
                len(required_addressed),
                len(required_items),
            ),
            "notTestedRequiredRequirementIds": [
                item["requirementId"]
                for item in required_items
                if item["coverageState"] == "not_tested"
            ],
            "items": items,
            "calculatedLocally": True,
        }

    @staticmethod
    def _assert_hr_report_has_no_automated_decision(result: dict[str, Any]) -> None:
        narrative_fields = (
            "summary",
            "recurringIssues",
            "pendingConfirmationClaims",
            "evidenceGaps",
            "contradictions",
            "pendingVerification",
            "suggestedNextChecks",
            "complianceWarnings",
        )
        narrative = json.dumps(
            {name: result.get(name) for name in narrative_fields},
            ensure_ascii=False,
        ).casefold()
        prohibited = (
            "建议录用",
            "直接录用",
            "自动录用",
            "建议淘汰",
            "直接淘汰",
            "自动淘汰",
            "recommend hiring",
            "recommend rejection",
        )
        if any(term in narrative for term in prohibited):
            raise ValueError("企业人才评估报告包含自动录用或淘汰建议，已拒绝保存")

    def reasoning_context(self, session_id: str) -> dict[str, Any]:
        session = self._get_session(session_id)
        context = self.context_builder.build(
            session.opportunity_id,
            session_purpose=session.session_purpose,
        )
        return self._model_context(context, session)

    def create_session(
        self,
        *,
        opportunity_id: str,
        mode: str,
        session_purpose: str = "practice",
        round_type: str = "comprehensive",
        difficulty: str = "normal",
        question_count: int = 5,
        interviewer_reasoner: InterviewReasonerSelection | dict[str, Any],
        candidate_reasoner: InterviewReasonerSelection | dict[str, Any],
        evaluator_reasoner: InterviewReasonerSelection | dict[str, Any],
    ) -> dict[str, Any]:
        if mode == "hr_assessment":
            # Employer-side assessment follows the live-interview freshness
            # contract even when a caller leaves the generic default in place.
            session_purpose = "actual_interview"
        context = self.context_builder.build(
            opportunity_id,
            session_purpose=session_purpose,
        )
        now = utc_now_iso()
        session = InterviewSession(
            session_id=f"interview_session_{uuid4().hex}",
            opportunity_id=opportunity_id.strip(),
            mode=mode,
            session_purpose=session_purpose,
            round_type=round_type,
            difficulty=difficulty,
            question_count=question_count,
            interviewer_reasoner=self._selection(interviewer_reasoner),
            candidate_reasoner=self._selection(candidate_reasoner),
            evaluator_reasoner=self._selection(evaluator_reasoner),
            context_bindings=self._bindings_from_context(context),
            created_at=now,
            updated_at=now,
        )
        self.repository.create_session(session)
        return self.get_session(session.session_id)

    def list_sessions(self, opportunity_id: str = "") -> list[dict[str, Any]]:
        return [
            {
                **session.to_dict(),
                "freshness": self.session_freshness(session.session_id),
            }
            for session in self.repository.list_sessions(opportunity_id)
        ]

    def _get_session(self, session_id: str) -> InterviewSession:
        session = self.repository.get_session(session_id)
        if session is None:
            raise ValueError("面试会话不存在")
        return session

    def session_freshness(self, session_id: str) -> dict[str, Any]:
        session = self._get_session(session_id)
        current_context = self.context_builder.build(
            session.opportunity_id,
            session_purpose=session.session_purpose,
        )
        current = self._bindings_from_context(current_context)
        stored = session.context_bindings
        changed = [
            name
            for name in InterviewContextBindings.__dataclass_fields__
            if getattr(current, name) != getattr(stored, name)
        ]
        return {
            "state": "current" if not changed else "stale",
            "current": not changed,
            "changedBindings": changed,
            "storedFingerprint": stored.fingerprint(),
            "currentFingerprint": current.fingerprint(),
        }

    def _assert_mutable_and_current(self, session: InterviewSession) -> dict[str, Any]:
        if session.status in {"completed", "cancelled"}:
            raise ValueError("已完成或已取消的面试会话不能继续生成内容")
        if session.status == "paused":
            raise ValueError("已暂停的面试会话必须先恢复，不能继续生成内容")
        freshness = self.session_freshness(session.session_id)
        if not freshness["current"]:
            raise ValueError(
                "岗位、要求、研究或已确认候选人事实已经变化；"
                "请基于最新上下文创建新面试会话"
            )
        return self.context_builder.build(
            session.opportunity_id,
            session_purpose=session.session_purpose,
        )

    @staticmethod
    def _reference_sets(context: dict[str, Any]) -> dict[str, set[str]]:
        raw = context.get("validReferences", {})
        if not isinstance(raw, dict):
            raise ValueError("面试上下文缺少合法引用集合")
        return {
            "candidate": set(map(str, raw.get("candidateClaimIds", []))),
            "requirement": set(map(str, raw.get("requirementIds", []))),
            "research": set(map(str, raw.get("researchEvidenceIds", []))),
        }

    @staticmethod
    def _validate_reference_values(
        supplied: list[str],
        allowed: set[str],
        label: str,
    ) -> None:
        unknown = sorted(set(supplied) - allowed)
        if unknown:
            raise ValueError(f"{label}引用了不存在或不可用于当前会话的记录：" + "、".join(unknown[:5]))

    def generate_question_set(self, session_id: str) -> dict[str, Any]:
        session = self._get_session(session_id)
        context = self._assert_mutable_and_current(session)
        if self.repository.list_questions(session.session_id):
            raise ValueError("当前面试会话已经生成题库")
        selection = session.interviewer_reasoner
        refs = self._reference_sets(context)
        result = self._reasoner(selection).generate_question_set(
            context=self._model_context(context, session),
            request={
                "mode": session.mode,
                "sessionPurpose": session.session_purpose,
                "roundType": session.round_type,
                "difficulty": session.difficulty,
                "questionCount": session.question_count,
                "scoreDimensions": list(INTERVIEW_SCORE_WEIGHTS),
            },
            model=selection.model,
        )
        validate_structured_payload(result, label="面试题库模型结果")
        raw_questions = result.get("questions")
        if not isinstance(raw_questions, list):
            raise ValueError("面试题库模型结果必须包含questions列表")
        if len(raw_questions) != session.question_count:
            raise ValueError(
                f"面试题库必须恰好包含{session.question_count}道题"
            )
        questions: list[InterviewQuestion] = []
        normalized_texts: set[str] = set()
        for ordinal, raw in enumerate(raw_questions, start=1):
            if not isinstance(raw, dict):
                raise ValueError("每道面试题必须是JSON对象")
            requirement_refs = self._strings(raw.get("requirementRefs"), "岗位要求引用")
            claim_refs = self._strings(raw.get("candidateClaimRefs"), "候选事实引用")
            research_refs = self._strings(raw.get("researchEvidenceRefs"), "研究证据引用")
            self._validate_reference_values(requirement_refs, refs["requirement"], "岗位要求")
            self._validate_reference_values(claim_refs, refs["candidate"], "候选事实")
            self._validate_reference_values(research_refs, refs["research"], "研究证据")
            text = str(raw.get("questionText", "")).strip()
            normalized = " ".join(text.casefold().split())
            if normalized in normalized_texts:
                raise ValueError("面试题库包含重复问题")
            normalized_texts.add(normalized)
            difficulty = str(raw.get("difficulty", session.difficulty)).strip()
            if difficulty not in INTERVIEW_DIFFICULTIES:
                raise ValueError("模型返回了无效的面试题难度")
            rubric = raw.get("rubric")
            if not isinstance(rubric, dict):
                raise ValueError("每道面试题必须包含隐藏rubric对象")
            question = InterviewQuestion(
                question_id=f"interview_question_{uuid4().hex}",
                session_id=session.session_id,
                ordinal=ordinal,
                question_type=str(raw.get("questionType", "general")).strip(),
                question_text=text,
                difficulty=difficulty,
                competency_tags=self._strings(raw.get("competencyTags"), "能力标签"),
                requirement_refs=requirement_refs,
                candidate_claim_refs=claim_refs,
                research_evidence_refs=research_refs,
                rubric=rubric,
                expected_minutes=int(raw.get("expectedMinutes", 3)),
                created_by=selection.provider,
            )
            question.validate()
            questions.append(question)
        # A long model call may race with a JD or evidence edit. Re-check before
        # the first persistent write.
        self._assert_mutable_and_current(session)
        updated = replace(
            session,
            status="active",
            current_ordinal=1,
            revision=session.revision + 1,
            updated_at=utc_now_iso(),
        )
        self.repository.insert_questions(
            updated,
            questions,
            expected_revision=session.revision,
        )
        return self.get_session(session.session_id)

    def submit_user_answer(
        self,
        session_id: str,
        question_id: str,
        answer_text: str,
    ) -> dict[str, Any]:
        session = self._get_session(session_id)
        self._assert_mutable_and_current(session)
        if session.mode not in {"user_practice", "hr_assessment"}:
            raise ValueError("只有真人练习或企业人才评估模式可以提交真人回答")
        question = self.repository.get_question(question_id)
        if question is None or question.session_id != session.session_id:
            raise ValueError("面试题不属于当前会话")
        if any(
            turn.question_id == question.question_id and turn.speaker == "user_candidate"
            for turn in self.repository.list_turns(session.session_id)
        ):
            raise ValueError("当前问题已经提交过用户回答")
        turns = self.repository.list_turns(session.session_id)
        turn = InterviewTurn(
            turn_id=f"interview_turn_{uuid4().hex}",
            session_id=session.session_id,
            question_id=question.question_id,
            sequence=len(turns) + 1,
            speaker="user_candidate",
            content=answer_text.strip(),
            provider="user",
        )
        turn.validate()
        updated = replace(
            session,
            status="active",
            current_ordinal=max(session.current_ordinal, question.ordinal),
            revision=session.revision + 1,
            updated_at=utc_now_iso(),
        )
        self.repository.add_turn(
            updated,
            turn,
            expected_revision=session.revision,
        )
        return turn.to_dict()

    def generate_ai_answer(self, session_id: str, question_id: str) -> dict[str, Any]:
        session = self._get_session(session_id)
        context = self._assert_mutable_and_current(session)
        if session.mode != "ai_demonstration":
            raise ValueError("只有AI示范模式可以生成AI候选人回答")
        question = self.repository.get_question(question_id)
        if question is None or question.session_id != session.session_id:
            raise ValueError("面试题不属于当前会话")
        if any(
            turn.question_id == question.question_id and turn.speaker == "ai_candidate"
            for turn in self.repository.list_turns(session.session_id)
        ):
            raise ValueError("当前问题已经生成过AI示范回答")
        selection = session.candidate_reasoner
        public_question = question.to_dict()
        public_question.pop("rubric", None)
        refs = self._reference_sets(context)
        result = self._reasoner(selection).generate_candidate_answer(
            context=self._model_context(context, session),
            question=public_question,
            model=selection.model,
        )
        validate_structured_payload(result, label="AI候选人回答结果")
        answer = str(result.get("answer", "")).strip()
        used_claim_ids = self._strings(result.get("usedClaimIds"), "AI回答事实引用")
        used_requirement_ids = self._strings(
            result.get("usedRequirementIds"),
            "AI回答岗位要求引用",
        )
        used_research_evidence_ids = self._strings(
            result.get("usedResearchEvidenceIds"),
            "AI回答企业研究引用",
        )
        self._validate_reference_values(
            used_claim_ids,
            refs["candidate"],
            "AI回答候选事实",
        )
        self._validate_reference_values(
            used_requirement_ids,
            refs["requirement"],
            "AI回答岗位要求",
        )
        self._validate_reference_values(
            used_research_evidence_ids,
            refs["research"],
            "AI回答企业研究",
        )
        audit_selection = session.evaluator_reasoner
        evaluator = self._reasoner(audit_selection)

        def audit_answer(
            candidate_answer: str,
            *,
            literal_guard: bool,
        ) -> tuple[dict[str, Any], bool]:
            audit_payload = evaluator.evaluate_answer(
                context=self._model_context(context, session),
                question=question.to_dict(),
                answer={
                    "content": candidate_answer,
                    "used_claim_ids": used_claim_ids,
                    "used_requirement_ids": used_requirement_ids,
                    "used_research_evidence_ids": used_research_evidence_ids,
                },
                model=audit_selection.model,
            )
            validate_structured_payload(
                audit_payload,
                label="AI候选人回答事实审计",
            )
            raw_findings = audit_payload.get("evidenceFindings", [])
            if not isinstance(raw_findings, list):
                raise ValueError(
                    "AI候选人回答事实审计必须包含evidenceFindings列表"
                )
            unsafe = False
            for raw_finding in raw_findings:
                if not isinstance(raw_finding, dict):
                    raise ValueError("AI候选人回答事实审计项必须是对象")
                state = str(raw_finding.get("state", "")).strip()
                if state not in {
                    "supported",
                    "pending_confirmation",
                    "conflicts",
                }:
                    raise ValueError("AI候选人回答事实审计状态无效")
                claim_ids = self._strings(
                    raw_finding.get("claimIds"),
                    "AI回答事实审计引用",
                )
                self._validate_reference_values(
                    claim_ids,
                    refs["candidate"],
                    "AI回答事实审计",
                )
                requirement_ids = self._strings(
                    raw_finding.get("requirementIds"),
                    "AI回答岗位审计引用",
                )
                research_evidence_ids = self._strings(
                    raw_finding.get("researchEvidenceIds"),
                    "AI回答研究审计引用",
                )
                self._validate_reference_values(
                    requirement_ids,
                    refs["requirement"],
                    "AI回答岗位审计",
                )
                self._validate_reference_values(
                    research_evidence_ids,
                    refs["research"],
                    "AI回答研究审计",
                )
                disclosed_hypothesis = self._finding_is_disclosed_hypothesis(
                    raw_finding,
                    question_text=str(
                        public_question.get(
                            "question_text",
                            public_question.get("questionText", ""),
                        )
                    ),
                )
                if (
                    state in {"pending_confirmation", "conflicts"}
                    and not disclosed_hypothesis
                ):
                    unsafe = True
            if literal_guard:
                unbound_literals = self._unbound_concrete_literals(
                    answer=candidate_answer,
                    context=context,
                    question=public_question,
                )
                for literal in unbound_literals:
                    raw_findings.append(
                        {
                            "excerpt": literal,
                            "state": "pending_confirmation",
                            "claimIds": [],
                            "requirementIds": [],
                            "researchEvidenceIds": [],
                            "note": (
                                "本地确定性守卫发现回答新增了候选人事实、"
                                "岗位要求、企业研究和问题均未出现的数字或"
                                "技术名词，纠偏时必须删除或改成无该字面量"
                                "的概念性说明。"
                            ),
                        }
                    )
                unsafe = unsafe or bool(unbound_literals)
            return audit_payload, unsafe

        audit, unsafe = audit_answer(answer, literal_guard=True)
        if unsafe:
            grounder = getattr(
                self._reasoner(selection),
                "ground_candidate_answer",
                None,
            )
            if callable(grounder):
                corrected = grounder(
                    context=self._model_context(context, session),
                    question=public_question,
                    draft={
                        "answer": answer,
                        "usedClaimIds": used_claim_ids,
                        "usedRequirementIds": used_requirement_ids,
                        "usedResearchEvidenceIds": used_research_evidence_ids,
                    },
                    audit=audit,
                    model=selection.model,
                )
                validate_structured_payload(
                    corrected,
                    label="AI候选人事实纠偏结果",
                )
                corrected_answer = str(
                    corrected.get("answer", "")
                ).strip()
                corrected_claim_ids = self._strings(
                    corrected.get("usedClaimIds"),
                    "AI纠偏回答事实引用",
                )
                self._validate_reference_values(
                    corrected_claim_ids,
                    refs["candidate"],
                    "AI纠偏回答候选事实",
                )
                corrected_requirement_ids = self._strings(
                    corrected.get("usedRequirementIds"),
                    "AI纠偏回答岗位要求引用",
                )
                corrected_research_evidence_ids = self._strings(
                    corrected.get("usedResearchEvidenceIds"),
                    "AI纠偏回答企业研究引用",
                )
                self._validate_reference_values(
                    corrected_requirement_ids,
                    refs["requirement"],
                    "AI纠偏回答岗位要求",
                )
                self._validate_reference_values(
                    corrected_research_evidence_ids,
                    refs["research"],
                    "AI纠偏回答企业研究",
                )
                if corrected_answer:
                    used_claim_ids = corrected_claim_ids
                    used_requirement_ids = corrected_requirement_ids
                    used_research_evidence_ids = corrected_research_evidence_ids
                    _, unsafe = audit_answer(
                        corrected_answer,
                        literal_guard=True,
                    )
                    if not unsafe:
                        answer = corrected_answer
            if unsafe:
                answer = self._grounded_answer_fallback(
                    context=context,
                    used_claim_ids=used_claim_ids,
                )
        # The candidate role never receives the hidden rubric. This assertion
        # also guards future adapters from accidentally mutating the projection.
        if "rubric" in public_question:
            raise RuntimeError("AI候选人上下文意外包含隐藏评分标准")
        turn = InterviewTurn(
            turn_id=f"interview_turn_{uuid4().hex}",
            session_id=session.session_id,
            question_id=question.question_id,
            sequence=len(self.repository.list_turns(session.session_id)) + 1,
            speaker="ai_candidate",
            content=answer,
            used_claim_ids=used_claim_ids,
            used_requirement_ids=used_requirement_ids,
            used_research_evidence_ids=used_research_evidence_ids,
            provider=selection.provider,
            model=selection.model,
        )
        turn.validate()
        self._assert_mutable_and_current(session)
        updated = replace(
            session,
            status="active",
            current_ordinal=max(session.current_ordinal, question.ordinal),
            revision=session.revision + 1,
            updated_at=utc_now_iso(),
        )
        self.repository.add_turn(
            updated,
            turn,
            expected_revision=session.revision,
        )
        return turn.to_dict()

    def evaluate_answer(self, session_id: str, answer_turn_id: str) -> dict[str, Any]:
        session = self._get_session(session_id)
        existing = self.repository.get_evaluation_for_answer(answer_turn_id)
        if existing is not None:
            if existing.session_id != session.session_id:
                raise ValueError("面试评分不属于当前会话")
            return existing.to_dict()
        context = self._assert_mutable_and_current(session)
        answer = self.repository.get_turn(answer_turn_id)
        if answer is None or answer.session_id != session.session_id:
            raise ValueError("面试回答不属于当前会话")
        if answer.speaker not in {"user_candidate", "ai_candidate"}:
            raise ValueError("只有候选人的回答可以评分")
        question = self.repository.get_question(answer.question_id)
        if question is None:
            raise ValueError("面试回答关联的题目不存在")
        selection = session.evaluator_reasoner
        refs = self._reference_sets(context)
        result = self._reasoner(selection).evaluate_answer(
            context=self._model_context(context, session),
            question=question.to_dict(),
            answer=answer.to_dict(),
            model=selection.model,
        )
        validate_structured_payload(result, label="面试评分模型结果")
        raw_scores = result.get("dimensionScores")
        if not isinstance(raw_scores, dict):
            raise ValueError("面试评分必须包含dimensionScores对象")
        dimension_scores: dict[str, int] = {}
        for name, value in raw_scores.items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("面试六维评分必须全部是整数")
            dimension_scores[str(name)] = value
        total = calculate_interview_score(dimension_scores)
        improved_claim_ids = self._strings(
            result.get("improvedAnswerClaimIds"),
            "改进回答事实引用",
        )
        self._validate_reference_values(
            improved_claim_ids,
            refs["candidate"],
            "改进回答候选事实",
        )
        raw_findings = result.get("evidenceFindings", [])
        if not isinstance(raw_findings, list):
            raise ValueError("面试事实核对结果必须是列表")
        evidence_findings: list[dict[str, Any]] = []
        for raw in raw_findings:
            if not isinstance(raw, dict):
                raise ValueError("每条面试事实核对结果必须是对象")
            state = str(raw.get("state", "")).strip()
            if state not in {"supported", "pending_confirmation", "conflicts"}:
                raise ValueError("面试事实核对状态无效")
            claim_ids = self._strings(raw.get("claimIds"), "事实核对引用")
            self._validate_reference_values(
                claim_ids,
                refs["candidate"],
                "事实核对候选事实",
            )
            requirement_ids = self._strings(
                raw.get("requirementIds"),
                "事实核对岗位要求引用",
            )
            research_evidence_ids = self._strings(
                raw.get("researchEvidenceIds"),
                "事实核对企业研究引用",
            )
            self._validate_reference_values(
                requirement_ids,
                refs["requirement"],
                "事实核对岗位要求",
            )
            self._validate_reference_values(
                research_evidence_ids,
                refs["research"],
                "事实核对企业研究",
            )
            evidence_findings.append(
                {
                    "excerpt": str(raw.get("excerpt", "")).strip(),
                    "state": state,
                    "claimIds": claim_ids,
                    "requirementIds": requirement_ids,
                    "researchEvidenceIds": research_evidence_ids,
                    "note": str(raw.get("note", "")).strip(),
                }
            )
        evaluation = InterviewEvaluation(
            evaluation_id=f"interview_evaluation_{uuid4().hex}",
            session_id=session.session_id,
            question_id=question.question_id,
            answer_turn_id=answer.turn_id,
            dimension_scores=dimension_scores,
            total_score=total,
            strengths=self._strings(result.get("strengths"), "回答优点"),
            weaknesses=self._strings(result.get("weaknesses"), "回答问题"),
            missing_points=self._strings(result.get("missingPoints"), "遗漏点"),
            evidence_findings=evidence_findings,
            pending_confirmation_claims=self._strings(
                result.get("pendingConfirmationClaims"),
                "待确认陈述",
            ),
            improved_answer=str(result.get("improvedAnswer", "")).strip(),
            improved_answer_claim_ids=improved_claim_ids,
            coaching_actions=self._strings(
                result.get("coachingActions"),
                "训练动作",
            ),
            follow_up_question=str(result.get("followUpQuestion", "")).strip(),
            provider=selection.provider,
            model=selection.model,
            context_fingerprint=session.context_bindings.fingerprint(),
        )
        evaluation.validate()
        self._assert_mutable_and_current(session)
        updated = replace(
            session,
            revision=session.revision + 1,
            updated_at=utc_now_iso(),
        )
        self.repository.save_evaluation(
            updated,
            evaluation,
            expected_revision=session.revision,
        )
        return evaluation.to_dict()

    def complete_session(self, session_id: str) -> dict[str, Any]:
        session = self._get_session(session_id)
        context = self._assert_mutable_and_current(session)
        questions = self.repository.list_questions(session.session_id)
        turns = self.repository.list_turns(session.session_id)
        evaluations = self.repository.list_evaluations(session.session_id)
        required_speaker = self._required_candidate_speaker(session.mode)
        evaluated_answers = {item.answer_turn_id for item in evaluations}
        missing_ordinals = []
        for question in questions:
            matching = [
                turn
                for turn in turns
                if turn.question_id == question.question_id
                and turn.speaker == required_speaker
            ]
            if not matching or all(turn.turn_id not in evaluated_answers for turn in matching):
                missing_ordinals.append(question.ordinal)
        if not questions:
            raise ValueError("面试会话尚未生成题库")
        if missing_ordinals:
            raise ValueError(
                "以下题目尚未完成回答和评分："
                + "、".join(map(str, missing_ordinals))
            )
        selected_evaluations = [
            evaluation
            for evaluation in evaluations
            if any(
                turn.turn_id == evaluation.answer_turn_id
                and turn.speaker == required_speaker
                for turn in turns
            )
        ]
        requirement_coverage = self._requirement_coverage(
            context,
            questions,
            turns,
            selected_evaluations,
            required_speaker=required_speaker,
        )
        selection = session.evaluator_reasoner
        report_context = self._model_context(context, session)
        report_context["localRequirementCoverage"] = deepcopy(requirement_coverage)
        result = self._reasoner(selection).generate_session_report(
            context=report_context,
            session=session.to_dict(),
            evaluations=[item.to_dict() for item in selected_evaluations],
            model=selection.model,
        )
        validate_structured_payload(result, label="面试复盘模型结果")
        if session.mode == "hr_assessment":
            self._assert_hr_report_has_no_automated_decision(result)
        dimension_averages = {
            name: round(
                sum(item.dimension_scores[name] for item in selected_evaluations)
                / len(selected_evaluations)
            )
            for name in INTERVIEW_SCORE_WEIGHTS
        }
        average_score = round(
            sum(item.total_score for item in selected_evaluations)
            / len(selected_evaluations)
        )
        maximum = max(dimension_averages.values())
        minimum = min(dimension_averages.values())
        pending = list(
            dict.fromkeys(
                [
                    *(
                        claim
                        for item in selected_evaluations
                        for claim in item.pending_confirmation_claims
                    ),
                    *self._strings(
                        result.get("pendingConfirmationClaims"),
                        "复盘待确认陈述",
                    ),
                ]
            )
        )
        is_hr_assessment = session.mode == "hr_assessment"
        local_contradictions = list(
            dict.fromkeys(
                str(finding.get("note") or finding.get("excerpt") or "").strip()
                for item in selected_evaluations
                for finding in item.evidence_findings
                if str(finding.get("state", "")) == "conflicts"
                and str(finding.get("note") or finding.get("excerpt") or "").strip()
            )
        )
        local_evidence_gaps = list(
            dict.fromkeys(
                point
                for item in selected_evaluations
                for point in item.missing_points
                if point.strip()
            )
        )
        local_next_checks = list(
            dict.fromkeys(
                item.follow_up_question.strip()
                for item in selected_evaluations
                if item.follow_up_question.strip()
            )
        )
        compliance_warnings = self._strings(
            result.get("complianceWarnings"),
            "企业评估合规提示",
        ) if is_hr_assessment else []
        if is_hr_assessment:
            compliance_warnings = list(
                dict.fromkeys(
                    [
                        "本报告只提供岗位相关证据整理，最终录用或淘汰必须由HR人工决定。",
                        *(
                            ["仍有必需岗位要求未在本次面试中覆盖。"]
                            if requirement_coverage["notTestedRequiredRequirementIds"]
                            else []
                        ),
                        *compliance_warnings,
                    ]
                )
            )
        report = InterviewSessionReport(
            report_id=f"interview_report_{uuid4().hex}",
            session_id=session.session_id,
            evaluations_fingerprint=evaluations_fingerprint(selected_evaluations),
            average_score=average_score,
            dimension_averages=dimension_averages,
            summary=str(result.get("summary", "")).strip(),
            strongest_dimensions=[
                name for name, value in dimension_averages.items() if value == maximum
            ],
            weakest_dimensions=[
                name for name, value in dimension_averages.items() if value == minimum
            ],
            recurring_issues=self._strings(
                result.get("recurringIssues"),
                "复盘重复问题",
            ),
            pending_confirmation_claims=pending,
            preparation_plan=(
                []
                if is_hr_assessment
                else self._strings(result.get("preparationPlan"), "复盘准备计划")
            ),
            readiness=(
                ""
                if is_hr_assessment
                else str(result.get("readiness", "needs_practice")).strip()
            ),
            report_type=("hr_assessment" if is_hr_assessment else "candidate_coaching"),
            requirement_coverage=requirement_coverage,
            evidence_gaps=(
                list(
                    dict.fromkeys(
                        [
                            *local_evidence_gaps,
                            *self._strings(result.get("evidenceGaps"), "企业评估证据缺口"),
                        ]
                    )
                )
                if is_hr_assessment
                else []
            ),
            contradictions=(
                list(
                    dict.fromkeys(
                        [
                            *local_contradictions,
                            *self._strings(result.get("contradictions"), "企业评估事实冲突"),
                        ]
                    )
                )
                if is_hr_assessment
                else []
            ),
            pending_verification=(
                list(
                    dict.fromkeys(
                        [
                            *pending,
                            *self._strings(result.get("pendingVerification"), "企业评估待核验项"),
                        ]
                    )
                )
                if is_hr_assessment
                else []
            ),
            suggested_next_checks=(
                list(
                    dict.fromkeys(
                        [
                            *local_next_checks,
                            *self._strings(result.get("suggestedNextChecks"), "企业评估后续核验"),
                        ]
                    )
                )
                if is_hr_assessment
                else []
            ),
            compliance_warnings=compliance_warnings,
            human_decision_required=is_hr_assessment,
            automated_hiring_decision=False,
            recommendation=("needs_human_review" if is_hr_assessment else ""),
            provider=selection.provider,
            model=selection.model,
            context_fingerprint=session.context_bindings.fingerprint(),
        )
        report.validate()
        self._assert_mutable_and_current(session)
        completed_at = utc_now_iso()
        updated = replace(
            session,
            status="completed",
            current_ordinal=session.question_count,
            revision=session.revision + 1,
            updated_at=completed_at,
            completed_at=completed_at,
        )
        self.repository.save_report(
            updated,
            report,
            expected_revision=session.revision,
        )
        return self.get_session(session.session_id, include_hidden_rubric=True)

    def run_ai_demonstration(self, session_id: str) -> dict[str, Any]:
        session = self._get_session(session_id)
        if session.mode != "ai_demonstration":
            raise ValueError("只有AI示范模式可以运行自动完整演示")
        if not self.repository.list_questions(session.session_id):
            self.generate_question_set(session.session_id)
        for question in self.repository.list_questions(session.session_id):
            turns = self.repository.list_turns(session.session_id)
            answer = next(
                (
                    turn
                    for turn in turns
                    if turn.question_id == question.question_id
                    and turn.speaker == "ai_candidate"
                ),
                None,
            )
            if answer is None:
                answer_payload = self.generate_ai_answer(
                    session.session_id,
                    question.question_id,
                )
                answer_id = str(answer_payload["turn_id"])
            else:
                answer_id = answer.turn_id
            self.evaluate_answer(session.session_id, answer_id)
        return self.complete_session(session.session_id)

    def pause_session(self, session_id: str) -> dict[str, Any]:
        session = self._get_session(session_id)
        self._assert_mutable_and_current(session)
        if session.status != "active":
            raise ValueError("只有进行中的面试会话可以暂停")
        updated = replace(
            session,
            status="paused",
            revision=session.revision + 1,
            updated_at=utc_now_iso(),
        )
        self.repository.update_session(updated, expected_revision=session.revision)
        return self.get_session(session.session_id)

    def resume_session(self, session_id: str) -> dict[str, Any]:
        session = self._get_session(session_id)
        if session.status != "paused":
            raise ValueError("只有已暂停的面试会话可以恢复")
        freshness = self.session_freshness(session.session_id)
        if not freshness["current"]:
            raise ValueError(
                "岗位、要求、研究或已确认候选人事实已经变化；"
                "请基于最新上下文创建新面试会话"
            )
        updated = replace(
            session,
            status="active",
            revision=session.revision + 1,
            updated_at=utc_now_iso(),
        )
        self.repository.update_session(updated, expected_revision=session.revision)
        return self.get_session(session.session_id)

    def get_session(
        self,
        session_id: str,
        *,
        include_hidden_rubric: bool = False,
    ) -> dict[str, Any]:
        session = self._get_session(session_id)
        question_records = self.repository.list_questions(session.session_id)
        turn_records = self.repository.list_turns(session.session_id)
        evaluation_records = self.repository.list_evaluations(session.session_id)
        context = self.context_builder.build(
            session.opportunity_id,
            session_purpose=session.session_purpose,
        )
        questions = []
        for item in question_records:
            payload = item.to_dict()
            if not include_hidden_rubric and session.status != "completed":
                payload.pop("rubric", None)
            questions.append(payload)
        report = self.repository.get_report(session.session_id)
        return {
            "session": session.to_dict(),
            "freshness": self.session_freshness(session.session_id),
            "questions": questions,
            "turns": [item.to_dict() for item in turn_records],
            "evaluations": [item.to_dict() for item in evaluation_records],
            "report": report.to_dict() if report else None,
            "requirementCoverage": self._requirement_coverage(
                context,
                question_records,
                turn_records,
                evaluation_records,
                required_speaker=self._required_candidate_speaker(session.mode),
            ),
            "assessmentDecisionBoundary": {
                "humanDecisionRequired": session.mode == "hr_assessment",
                "automatedHiringDecision": False,
                "recommendation": (
                    "needs_human_review" if session.mode == "hr_assessment" else ""
                ),
                "protectedAttributeInferenceAllowed": False,
            },
            "candidateFactsRemainReadOnly": True,
            "liveExternalWritesEnabled": False,
        }
