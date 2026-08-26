from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import json
import re
import sqlite3
from typing import Any
from uuid import uuid4

from .candidate_evidence import CandidateEvidenceService
from .career_analysis import infer_employment_type
from .career_models import (
    JobRequirement,
    job_requirements_fingerprint,
    opportunity_source_fingerprint,
    utc_now_iso,
)
from .career_store import CareerRepository
from .career_search_plan import (
    opportunity_matches_direction,
    parse_direction_scope,
)
from .interview_lab import InterviewLabRepository, InterviewLabService
from .job_requirement_ledger import (
    RESPONSIBILITY_THEME_CATALOG,
    SKILL_CATALOG,
    responsibility_theme_names,
)
from .learning_models import (
    LEARNING_POLICY_VERSION,
    LearningAttempt,
    LearningGap,
    LearningPlan,
    LearningTask,
    semantic_fingerprint,
)
from .payload_limits import validate_structured_payload


LEARNING_TABLES = frozenset(
    {"learning_plans", "learning_gaps", "learning_tasks", "learning_attempts"}
)
IMPORTANCE_SCORES = {"required": 100, "preferred": 65, "unknown": 45}
LEARNABILITY_SCORES = {
    "quick": 100,
    "medium": 60,
    "long": 25,
    "unknown": 40,
}
SOFT_DIMENSION_GAPS = {
    "structure": "结构化表达",
    "clarity": "表达清晰度",
    "evidence_quality": "证据支撑",
    "honesty": "事实边界",
}
RESPONSIBILITY_LEARNING_METADATA: dict[str, dict[str, str]] = {
    "Agent系统设计与工作流编排": {
        "learnability": "quick",
        "focus": "用状态机、工具白名单、持久化、幂等、人工审批和失败恢复设计一个可审计Agent流程",
    },
    "RAG与企业知识库建设": {
        "learnability": "quick",
        "focus": "完成文档切分、检索、重排、引用、权限过滤、更新和离线评测闭环",
    },
    "大模型接入、微调与推理": {
        "learnability": "medium",
        "focus": "比较模型接入、提示、微调与推理部署方案，并量化质量、时延、成本和安全边界",
    },
    "模型与Agent评测优化": {
        "learnability": "medium",
        "focus": "建立基准任务、事实性、任务成功率、延迟、成本、红队和回归质量门",
    },
    "后端服务与API集成": {
        "learnability": "quick",
        "focus": "实现带鉴权、超时、重试、幂等、错误处理、测试和可观测性的类型化接口",
    },
    "生产部署、运维与可观测性": {
        "learnability": "medium",
        "focus": "完成部署、监控、日志、告警、权限、审计、降级、恢复和历史回放方案",
    },
    "数据处理与质量治理": {
        "learnability": "quick",
        "focus": "建立数据清洗、质量规则、血缘、异常检测、反馈闭环和可复现验证",
    },
    "业务需求分析与解决方案设计": {
        "learnability": "quick",
        "focus": "从业务目标、现状流程、角色痛点、约束和指标出发，形成可验收的AI解决方案",
    },
    "项目交付与客户协作": {
        "learnability": "medium",
        "focus": "练习范围澄清、里程碑、风险、资源协调、变更控制、验收和上线复盘",
    },
    "跨团队协作与技术支持": {
        "learnability": "quick",
        "focus": "用责任边界、决策记录、问题升级、技术文档和可验证节点推进跨团队协作",
    },
    "自动化控制与机器人系统": {
        "learnability": "medium",
        "focus": "结合传感、控制、通信、仿真、安全联锁和现场调试完成可运行练习",
    },
    "技术研究与原型验证": {
        "learnability": "quick",
        "focus": "围绕明确假设完成资料调研、最小原型、对照实验、结果记录和是否继续的判断",
    },
}


def _json(payload: object, *, label: str) -> str:
    validate_structured_payload(payload, label=label)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _weighted_known(parts: list[tuple[int | None, int]]) -> int:
    """Average only known components; unknown never silently becomes zero."""

    known = [(value, weight) for value, weight in parts if value is not None]
    if not known:
        return 0
    return round(sum(value * weight for value, weight in known) / sum(weight for _, weight in known))


def _normalized(value: str) -> str:
    return re.sub(r"\s+", " ", value.casefold()).strip()


def _alias_matches(alias: str, text: str) -> bool:
    needle = _normalized(alias)
    haystack = _normalized(text)
    if needle.isascii() and needle.isalnum() and len(needle) <= 3:
        return re.search(
            rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])",
            haystack,
        ) is not None
    return bool(needle and needle in haystack)


def _aliases(canonical_name: str) -> tuple[str, ...]:
    metadata = SKILL_CATALOG.get(canonical_name, {})
    values = tuple(str(item) for item in metadata.get("aliases", ()))
    if not values:
        values = tuple(
            str(item)
            for item in RESPONSIBILITY_THEME_CATALOG.get(canonical_name, ())
        )
    return values or (canonical_name,)


def _learning_metadata(canonical_name: str) -> dict[str, str]:
    raw_skill = SKILL_CATALOG.get(canonical_name, {})
    if raw_skill:
        return {
            "learnability": str(raw_skill.get("learnability", "unknown")),
            "focus": str(
                raw_skill.get("focus", "结合目标岗位完成一个可验证练习")
            ),
        }
    return RESPONSIBILITY_LEARNING_METADATA.get(
        canonical_name,
        {
            "learnability": "unknown",
            "focus": "结合目标岗位完成一个可验证练习",
        },
    )


def _covers(canonical_name: str, candidate_text: str) -> bool:
    return any(_alias_matches(alias, candidate_text) for alias in _aliases(canonical_name))


def _education_satisfied(profile_education: str, requirement_name: str) -> bool:
    levels = {"大专": 1, "本科": 2, "硕士": 3, "博士": 4}
    profile_level = max(
        (score for label, score in levels.items() if label in profile_education),
        default=0,
    )
    requirement_level = max(
        (score for label, score in levels.items() if label in requirement_name),
        default=0,
    )
    return bool(profile_level and requirement_level and profile_level >= requirement_level)


class LearningPlanRepository:
    def __init__(self, career_repository: CareerRepository) -> None:
        self.career_repository = career_repository
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        missing = sorted(LEARNING_TABLES - {str(row["name"]) for row in rows})
        if missing:
            raise RuntimeError(
                "学习训练中心数据库尚未升级到v11，缺少数据表："
                + "、".join(missing)
            )

    @staticmethod
    def _plan_from_row(row: sqlite3.Row) -> LearningPlan:
        return LearningPlan(
            plan_id=str(row["plan_id"]),
            profile_id=str(row["profile_id"]),
            opportunity_id=str(row["opportunity_id"]),
            source_session_ids=list(json.loads(row["source_session_ids_json"])),
            status=str(row["status"]),
            input_fingerprint=str(row["input_fingerprint"]),
            policy_version=str(row["policy_version"]),
            weekly_minutes=int(row["weekly_minutes"]),
            duration_days=int(row["duration_days"]),
            revision=int(row["revision"]),
            created_by=str(row["created_by"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            activated_at=str(row["activated_at"]),
            completed_at=str(row["completed_at"]),
        )

    @staticmethod
    def _gap_from_row(row: sqlite3.Row) -> LearningGap:
        return LearningGap.from_dict(json.loads(row["payload_json"]))

    @staticmethod
    def _task_from_row(row: sqlite3.Row) -> LearningTask:
        return LearningTask.from_dict(json.loads(row["payload_json"]))

    @staticmethod
    def _attempt_from_row(row: sqlite3.Row) -> LearningAttempt:
        return LearningAttempt(
            attempt_id=str(row["attempt_id"]),
            task_id=str(row["task_id"]),
            source_session_id=str(row["source_session_id"]),
            result=str(row["result"]),
            content_hash=str(row["content_hash"]),
            created_by=str(row["created_by"]),
            created_at=str(row["created_at"]),
        )

    def create(
        self,
        plan: LearningPlan,
        gaps: list[LearningGap],
        tasks: list[LearningTask],
    ) -> None:
        plan.validate()
        if any(item.plan_id != plan.plan_id for item in [*gaps, *tasks]):
            raise ValueError("学习缺口或任务不能写入其他计划")
        gap_ids = {item.gap_id for item in gaps}
        if any(task.gap_id not in gap_ids for task in tasks):
            raise ValueError("学习任务引用了不存在的缺口")
        with self.career_repository._connection() as connection:
            connection.execute(
                """
                INSERT INTO learning_plans(
                    plan_id, profile_id, opportunity_id,
                    source_session_ids_json, status, input_fingerprint,
                    policy_version, weekly_minutes, duration_days, revision,
                    created_by, created_at, updated_at, activated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan.plan_id,
                    plan.profile_id,
                    plan.opportunity_id,
                    _json(plan.source_session_ids, label="学习计划来源会话"),
                    plan.status,
                    plan.input_fingerprint,
                    plan.policy_version,
                    plan.weekly_minutes,
                    plan.duration_days,
                    plan.revision,
                    plan.created_by,
                    plan.created_at,
                    plan.updated_at,
                    plan.activated_at,
                    plan.completed_at,
                ),
            )
            connection.executemany(
                """
                INSERT INTO learning_gaps(
                    gap_id, plan_id, canonical_name, gap_type,
                    coverage_state, priority_score, learnability,
                    confidence, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        gap.gap_id,
                        gap.plan_id,
                        gap.canonical_name,
                        gap.gap_type,
                        gap.coverage_state,
                        gap.priority_score,
                        gap.learnability,
                        gap.confidence,
                        _json(gap.to_dict(), label="学习缺口"),
                        gap.created_at,
                    )
                    for gap in gaps
                ],
            )
            connection.executemany(
                """
                INSERT INTO learning_tasks(
                    task_id, plan_id, gap_id, task_type, status,
                    payload_json, revision, created_by,
                    created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        task.task_id,
                        task.plan_id,
                        task.gap_id,
                        task.task_type,
                        task.status,
                        _json(task.to_dict(), label="学习任务"),
                        task.revision,
                        task.created_by,
                        task.created_at,
                        task.updated_at,
                        task.completed_at,
                    )
                    for task in tasks
                ],
            )

    def get_plan(self, plan_id: str) -> LearningPlan | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM learning_plans WHERE plan_id = ?",
                (plan_id.strip(),),
            ).fetchone()
        return self._plan_from_row(row) if row else None

    def list_plans(self, profile_id: str = "primary") -> list[LearningPlan]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM learning_plans WHERE profile_id = ?
                ORDER BY updated_at DESC, plan_id
                """,
                (profile_id.strip(),),
            ).fetchall()
        return [self._plan_from_row(row) for row in rows]

    def list_gaps(self, plan_id: str) -> list[LearningGap]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM learning_gaps WHERE plan_id = ?
                ORDER BY priority_score DESC, gap_id
                """,
                (plan_id.strip(),),
            ).fetchall()
        return [self._gap_from_row(row) for row in rows]

    def get_gap(self, gap_id: str) -> LearningGap | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM learning_gaps WHERE gap_id = ?",
                (gap_id.strip(),),
            ).fetchone()
        return self._gap_from_row(row) if row else None

    def list_tasks(self, plan_id: str) -> list[LearningTask]:
        with self.career_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM learning_tasks WHERE plan_id = ?
                ORDER BY created_at, task_id
                """,
                (plan_id.strip(),),
            ).fetchall()
        return [self._task_from_row(row) for row in rows]

    def get_task(self, task_id: str) -> LearningTask | None:
        with self.career_repository._connection() as connection:
            row = connection.execute(
                "SELECT * FROM learning_tasks WHERE task_id = ?",
                (task_id.strip(),),
            ).fetchone()
        return self._task_from_row(row) if row else None

    def list_attempts(self, task_id: str = "", *, plan_id: str = "") -> list[LearningAttempt]:
        values: tuple[object, ...]
        if task_id.strip():
            sql = "SELECT * FROM learning_attempts WHERE task_id = ? ORDER BY created_at, attempt_id"
            values = (task_id.strip(),)
        elif plan_id.strip():
            sql = """
                SELECT attempts.* FROM learning_attempts AS attempts
                JOIN learning_tasks AS tasks ON tasks.task_id = attempts.task_id
                WHERE tasks.plan_id = ? ORDER BY attempts.created_at, attempts.attempt_id
            """
            values = (plan_id.strip(),)
        else:
            raise ValueError("读取学习尝试必须指定任务或计划")
        with self.career_repository._connection() as connection:
            rows = connection.execute(sql, values).fetchall()
        return [self._attempt_from_row(row) for row in rows]

    def insert_codex_task(
        self,
        task: LearningTask,
        *,
        expected_plan_revision: int,
    ) -> LearningPlan:
        task.validate()
        if task.created_by != "codex" or task.status != "draft":
            raise ValueError("Codex只能创建草稿学习任务")
        with self.career_repository._connection() as connection:
            duplicate = connection.execute(
                """
                SELECT 1 FROM learning_tasks
                WHERE plan_id = ? AND gap_id = ? AND task_type = ? AND created_by = 'codex'
                """,
                (task.plan_id, task.gap_id, task.task_type),
            ).fetchone()
            if duplicate is not None:
                raise ValueError("同一缺口已经存在同类型Codex草稿任务")
            now = utc_now_iso()
            updated = connection.execute(
                """
                UPDATE learning_plans SET revision = revision + 1, updated_at = ?
                WHERE plan_id = ? AND revision = ? AND status = 'draft'
                """,
                (now, task.plan_id, expected_plan_revision),
            )
            if updated.rowcount != 1:
                raise ValueError("学习计划已变化、已激活或不存在，请刷新后重试")
            connection.execute(
                """
                INSERT INTO learning_tasks(
                    task_id, plan_id, gap_id, task_type, status,
                    payload_json, revision, created_by,
                    created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.task_id,
                    task.plan_id,
                    task.gap_id,
                    task.task_type,
                    task.status,
                    _json(task.to_dict(), label="Codex学习任务草稿"),
                    task.revision,
                    task.created_by,
                    task.created_at,
                    task.updated_at,
                    task.completed_at,
                ),
            )
            row = connection.execute(
                "SELECT * FROM learning_plans WHERE plan_id = ?",
                (task.plan_id,),
            ).fetchone()
        if row is None:
            raise RuntimeError("写入Codex草稿后无法读取学习计划")
        return self._plan_from_row(row)

    def activate(self, plan: LearningPlan, *, expected_revision: int) -> None:
        plan.validate()
        with self.career_repository._connection() as connection:
            updated = connection.execute(
                """
                UPDATE learning_plans
                SET status = ?, revision = ?, updated_at = ?, activated_at = ?
                WHERE plan_id = ? AND revision = ? AND status = 'draft'
                """,
                (
                    plan.status,
                    plan.revision,
                    plan.updated_at,
                    plan.activated_at,
                    plan.plan_id,
                    expected_revision,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("学习计划已变化或不再是草稿")
            rows = connection.execute(
                "SELECT * FROM learning_tasks WHERE plan_id = ? AND status = 'draft'",
                (plan.plan_id,),
            ).fetchall()
            for row in rows:
                task = replace(
                    self._task_from_row(row),
                    status="active",
                    revision=int(row["revision"]) + 1,
                    updated_at=plan.updated_at,
                )
                connection.execute(
                    """
                    UPDATE learning_tasks
                    SET status = ?, revision = ?, payload_json = ?, updated_at = ?
                    WHERE task_id = ? AND revision = ?
                    """,
                    (
                        task.status,
                        task.revision,
                        _json(task.to_dict(), label="激活学习任务"),
                        task.updated_at,
                        task.task_id,
                        int(row["revision"]),
                    ),
                )

    def save_task(self, task: LearningTask, *, expected_revision: int) -> None:
        task.validate()
        with self.career_repository._connection() as connection:
            updated = connection.execute(
                """
                UPDATE learning_tasks
                SET status = ?, revision = ?, payload_json = ?,
                    updated_at = ?, completed_at = ?
                WHERE task_id = ? AND revision = ?
                """,
                (
                    task.status,
                    task.revision,
                    _json(task.to_dict(), label="学习任务更新"),
                    task.updated_at,
                    task.completed_at,
                    task.task_id,
                    expected_revision,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("学习任务已变化，请刷新后重试")

    def add_attempt(
        self,
        attempt: LearningAttempt,
        *,
        task_update: LearningTask | None = None,
        expected_task_revision: int,
    ) -> LearningAttempt:
        attempt.validate()
        with self.career_repository._connection() as connection:
            existing = connection.execute(
                """
                SELECT * FROM learning_attempts
                WHERE task_id = ? AND content_hash = ?
                """,
                (attempt.task_id, attempt.content_hash),
            ).fetchone()
            if existing is not None:
                return self._attempt_from_row(existing)
            current_task = connection.execute(
                "SELECT revision FROM learning_tasks WHERE task_id = ?",
                (attempt.task_id,),
            ).fetchone()
            if (
                current_task is None
                or int(current_task["revision"]) != expected_task_revision
            ):
                raise ValueError("学习任务已变化，请刷新后重试")
            if task_update is not None:
                task_update.validate()
                updated = connection.execute(
                    """
                    UPDATE learning_tasks
                    SET status = ?, revision = ?, payload_json = ?, updated_at = ?
                    WHERE task_id = ? AND revision = ?
                    """,
                    (
                        task_update.status,
                        task_update.revision,
                        _json(task_update.to_dict(), label="学习尝试任务状态"),
                        task_update.updated_at,
                        task_update.task_id,
                        expected_task_revision,
                    ),
                )
                if updated.rowcount != 1:
                    raise ValueError("学习任务已变化，请刷新后重试")
            connection.execute(
                """
                INSERT INTO learning_attempts(
                    attempt_id, task_id, source_session_id, result,
                    content_hash, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt.attempt_id,
                    attempt.task_id,
                    attempt.source_session_id,
                    attempt.result,
                    attempt.content_hash,
                    attempt.created_by,
                    attempt.created_at,
                ),
            )
        return attempt


class LearningPlanService:
    """Deterministic bridge from JD and real practice evidence to trackable tasks."""

    def __init__(self, career_repository: CareerRepository) -> None:
        self.career_repository = career_repository
        self.repository = LearningPlanRepository(career_repository)
        self.interviews = InterviewLabRepository(career_repository)

    def _scope_opportunities(self, profile_id: str, opportunity_id: str) -> list[object]:
        normalized = opportunity_id.strip()
        direction = parse_direction_scope(normalized)
        if direction is not None:
            return [
                item
                for item in self.career_repository.list_opportunities()
                if infer_employment_type(item) == "全职"
                and item.data_quality_state != "stale"
                and item.status.value not in {"rejected", "archived"}
                and opportunity_matches_direction(item, direction.direction_id)
            ]
        if normalized:
            opportunity = self.career_repository.get_opportunity(normalized)
            if opportunity is None:
                raise ValueError("岗位不存在，无法创建学习计划")
            return [opportunity]
        profile = self.career_repository.load_profile(profile_id)
        preferred = set(profile.preferred_employment_types)
        return [
            item
            for item in self.career_repository.list_opportunities()
            if not preferred or infer_employment_type(item) in preferred
            if item.data_quality_state != "stale"
            and item.status.value not in {"rejected", "archived"}
        ]

    def _completed_current_user_sessions(
        self,
        opportunity_ids: set[str],
    ) -> list[dict[str, Any]]:
        lab = InterviewLabService(self.career_repository)
        results: list[dict[str, Any]] = []
        for session in self.interviews.list_sessions():
            if session.mode != "user_practice" or session.status != "completed":
                continue
            if opportunity_ids and session.opportunity_id not in opportunity_ids:
                continue
            try:
                freshness = lab.session_freshness(session.session_id)
            except ValueError:
                continue
            if not freshness["current"]:
                continue
            report = self.interviews.get_report(session.session_id)
            if report is None:
                continue
            questions = {
                item.question_id: item
                for item in self.interviews.list_questions(session.session_id)
            }
            user_turn_ids = {
                item.turn_id
                for item in self.interviews.list_turns(session.session_id)
                if item.speaker == "user_candidate"
            }
            evaluations = [
                item
                for item in self.interviews.list_evaluations(session.session_id)
                if item.answer_turn_id in user_turn_ids
            ]
            if not evaluations:
                continue
            results.append(
                {
                    "session": session,
                    "questions": questions,
                    "evaluations": evaluations,
                    "report": report,
                    "freshness": freshness,
                }
            )
        return results

    def _input_snapshot(
        self,
        *,
        profile_id: str,
        opportunity_id: str,
        weekly_minutes: int,
        duration_days: int,
    ) -> dict[str, Any]:
        opportunities = self._scope_opportunities(profile_id, opportunity_id)
        if parse_direction_scope(opportunity_id) is not None and not opportunities:
            raise ValueError("该求职方向尚无可用岗位，无法生成方向学习计划")
        opportunity_ids = {str(item.opportunity_id) for item in opportunities}
        requirements = sorted(
            (
                item
                for item in self.career_repository.list_job_requirements()
                if item.opportunity_id in opportunity_ids
            ),
            key=lambda item: item.requirement_id,
        )
        sessions = self._completed_current_user_sessions(opportunity_ids)
        session_semantics = []
        for item in sessions:
            session = item["session"]
            evaluations = []
            for evaluation in item["evaluations"]:
                payload = evaluation.to_dict()
                payload.pop("created_at", None)
                evaluations.append(payload)
            session_semantics.append(
                {
                    "sessionId": session.session_id,
                    "opportunityId": session.opportunity_id,
                    "contextFingerprint": session.context_bindings.fingerprint(),
                    "evaluations": evaluations,
                    "evaluationsFingerprint": item["report"].evaluations_fingerprint,
                }
            )
        payload = {
            "policyVersion": LEARNING_POLICY_VERSION,
            "profileId": profile_id,
            "opportunityId": opportunity_id.strip(),
            "weeklyMinutes": weekly_minutes,
            "durationDays": duration_days,
            "candidateFactsFingerprint": self.career_repository.candidate_facts_fingerprint(
                profile_id,
                purpose="analysis",
            ),
            "requirementsFingerprint": job_requirements_fingerprint(requirements),
            "opportunitySourceFingerprints": sorted(
                opportunity_source_fingerprint(item) for item in opportunities
            ),
            "interviewSignals": session_semantics,
        }
        return {
            "fingerprint": semantic_fingerprint(payload),
            "payload": payload,
            "opportunities": opportunities,
            "requirements": requirements,
            "sessions": sessions,
        }

    def _candidate_projection(self, profile_id: str) -> tuple[str, list[dict[str, Any]]]:
        profile = self.career_repository.load_profile(profile_id)
        snapshot = CandidateEvidenceService(self.career_repository).confirmed_snapshot(
            profile_id,
            purpose="analysis",
        )
        claims = [item for item in snapshot.get("claims", []) if isinstance(item, dict)]
        parts: list[str] = [
            " ".join(profile.skills),
            profile.projects,
            profile.work_experience,
            profile.certificates,
            profile.capability_summary,
        ]
        for claim in claims:
            parts.extend(
                [
                    str(claim.get("statement", "")),
                    str(claim.get("canonicalName", "")),
                    " ".join(map(str, claim.get("skills", []))),
                    " ".join(map(str, claim.get("technicalStack", []))),
                ]
            )
        return _normalized(" ".join(parts)), claims

    @staticmethod
    def _alternative_covered(requirement: JobRequirement, candidate_text: str) -> bool:
        text = requirement.requirement_text
        if not any(marker in text for marker in ("之一", "任一", "任一种", "至少一种", "或")):
            return False
        alternatives = [
            canonical
            for canonical in SKILL_CATALOG
            if any(_alias_matches(alias, text) for alias in _aliases(canonical))
        ]
        return len(alternatives) >= 2 and any(
            _covers(canonical, candidate_text) for canonical in alternatives
        )

    @staticmethod
    def _claim_refs(canonical_name: str, claims: list[dict[str, Any]]) -> list[str]:
        refs = []
        for claim in claims:
            text = " ".join(
                (
                    str(claim.get("statement", "")),
                    str(claim.get("canonicalName", "")),
                    " ".join(map(str, claim.get("skills", []))),
                    " ".join(map(str, claim.get("technicalStack", []))),
                )
            )
            if _covers(canonical_name, text):
                identifier = str(claim.get("claimId", "")).strip()
                if identifier:
                    refs.append(identifier)
        return list(dict.fromkeys(refs))

    @staticmethod
    def _interview_signals(
        sessions: list[dict[str, Any]],
    ) -> tuple[dict[str, list[tuple[str, int]]], dict[str, list[tuple[str, int]]]]:
        by_requirement: dict[str, list[tuple[str, int]]] = defaultdict(list)
        by_dimension: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for item in sessions:
            questions = item["questions"]
            for evaluation in item["evaluations"]:
                question = questions.get(evaluation.question_id)
                if question is None:
                    continue
                technical_score = round(
                    evaluation.dimension_scores["technical_accuracy"] * 0.5
                    + evaluation.dimension_scores["relevance"] * 0.3
                    + evaluation.dimension_scores["evidence_quality"] * 0.2
                )
                for requirement_id in question.requirement_refs:
                    by_requirement[requirement_id].append(
                        (evaluation.evaluation_id, technical_score)
                    )
                for dimension_name in SOFT_DIMENSION_GAPS:
                    by_dimension[dimension_name].append(
                        (
                            evaluation.evaluation_id,
                            evaluation.dimension_scores[dimension_name],
                        )
                    )
        return by_requirement, by_dimension

    @staticmethod
    def _gap_id(plan_id: str, gap_type: str, canonical_name: str) -> str:
        digest = semantic_fingerprint([plan_id, gap_type, canonical_name])[:24]
        return f"learning_gap_{digest}"

    def _build_gaps(
        self,
        *,
        plan_id: str,
        profile_id: str,
        requirements: list[JobRequirement],
        sessions: list[dict[str, Any]],
    ) -> list[LearningGap]:
        profile = self.career_repository.load_profile(profile_id)
        candidate_text, claims = self._candidate_projection(profile_id)
        requirement_signals, dimension_signals = self._interview_signals(sessions)
        grouped: dict[tuple[str, str], list[JobRequirement]] = defaultdict(list)
        for requirement in requirements:
            if requirement.category in {"skill", "language", "certificate"}:
                grouped[("skill", requirement.canonical_name)].append(requirement)
            elif requirement.category == "responsibility":
                for theme in responsibility_theme_names(
                    requirement.requirement_text
                ):
                    grouped[("responsibility", theme)].append(requirement)
            elif requirement.category in {"education", "experience", "work_condition"}:
                if requirement.category == "education" and _education_satisfied(
                    profile.education,
                    requirement.canonical_name,
                ):
                    continue
                grouped[("constraint", requirement.canonical_name)].append(requirement)

        gaps: list[LearningGap] = []
        scoped_opportunity_ids = {
            item.opportunity_id for values in grouped.values() for item in values
        }
        scoped_companies = {
            opportunity.company_name
            for identifier in scoped_opportunity_ids
            if (opportunity := self.career_repository.get_opportunity(identifier))
            is not None
        }
        for (gap_type, canonical_name), values in grouped.items():
            requirement_refs = sorted({item.requirement_id for item in values})
            demand_opportunity_ids = {
                item.opportunity_id for item in values
            }
            demand_companies = {
                opportunity.company_name
                for identifier in demand_opportunity_ids
                if (opportunity := self.career_repository.get_opportunity(identifier))
                is not None
            }
            demand_job_frequency_score = round(
                len(demand_opportunity_ids)
                / max(1, len(scoped_opportunity_ids))
                * 100
            )
            demand_company_frequency_score = round(
                len(demand_companies) / max(1, len(scoped_companies)) * 100
            )
            importance_score = max(
                IMPORTANCE_SCORES[item.importance] for item in values
            )
            demand_score = round(
                demand_job_frequency_score * 0.55
                + demand_company_frequency_score * 0.2
                + importance_score * 0.25
            )
            confidence = max(item.confidence for item in values)
            if gap_type == "constraint":
                gap = LearningGap(
                    gap_id=self._gap_id(plan_id, gap_type, canonical_name),
                    plan_id=plan_id,
                    canonical_name=canonical_name,
                    gap_type="constraint",
                    coverage_state="constraint",
                    priority_score=demand_score,
                    learnability="constraint",
                    confidence=confidence,
                    requirement_refs=requirement_refs,
                    demand_score=demand_score,
                    demand_job_count=len(demand_opportunity_ids),
                    demand_company_count=len(demand_companies),
                    demand_job_frequency_score=demand_job_frequency_score,
                    rationale_codes=["hard_constraint", "not_short_term_learnable"],
                )
                gap.validate()
                gaps.append(gap)
                continue

            covered = _covers(canonical_name, candidate_text) or any(
                self._alternative_covered(item, candidate_text) for item in values
            )
            candidate_claim_refs = self._claim_refs(canonical_name, claims)
            signals = [
                signal
                for requirement_id in requirement_refs
                for signal in requirement_signals.get(requirement_id, [])
            ]
            evaluation_refs = list(dict.fromkeys(identifier for identifier, _ in signals))
            interview_deficit: int | None = None
            if gap_type == "responsibility":
                # A broad legacy profile mention is enough to schedule a
                # validation interview, but only a user-confirmed structured
                # claim can suppress a responsibility-theme gap.
                coverage_state = (
                    "confirmed_claim"
                    if candidate_claim_refs
                    else "needs_validation"
                    if covered
                    else "missing_claim"
                )
            else:
                coverage_state = "confirmed_claim" if covered else "missing_claim"
            if signals:
                average = round(sum(score for _, score in signals) / len(signals))
                interview_deficit = 100 - average
                if covered and average < 70:
                    coverage_state = "practice_weak" if len(signals) >= 2 else "needs_validation"
                elif covered and average >= 80:
                    coverage_state = "practice_strong"
            if coverage_state in {"confirmed_claim", "practice_strong"}:
                continue
            if gap_type == "responsibility":
                learnability = _learning_metadata(canonical_name)["learnability"]
            else:
                learnability = next(
                    (
                        item.learnability
                        for item in values
                        if item.learnability in LEARNABILITY_SCORES
                    ),
                    "unknown",
                )
            priority = _weighted_known(
                [
                    (demand_score, 45),
                    (interview_deficit, 35),
                    (LEARNABILITY_SCORES[learnability], 20),
                ]
            )
            gap = LearningGap(
                gap_id=self._gap_id(plan_id, gap_type, canonical_name),
                plan_id=plan_id,
                canonical_name=canonical_name,
                gap_type="skill",
                coverage_state=coverage_state,
                priority_score=priority,
                learnability=learnability,
                confidence=min(100, confidence + (5 if signals else 0)),
                requirement_refs=requirement_refs,
                evaluation_refs=evaluation_refs,
                candidate_claim_refs=candidate_claim_refs,
                demand_score=demand_score,
                demand_job_count=len(demand_opportunity_ids),
                demand_company_count=len(demand_companies),
                demand_job_frequency_score=demand_job_frequency_score,
                interview_deficit_score=interview_deficit,
                rationale_codes=[
                    "job_requirement",
                    *(
                        ["responsibility_theme"]
                        if gap_type == "responsibility"
                        else []
                    ),
                    (
                        "candidate_claim_missing"
                        if not candidate_claim_refs
                        else "practice_signal"
                    ),
                    *(
                        ["legacy_profile_needs_validation"]
                        if gap_type == "responsibility"
                        and covered
                        and not candidate_claim_refs
                        else []
                    ),
                    *(
                        ["interview_observed"]
                        if signals
                        else ["interview_unknown"]
                    ),
                ],
            )
            gap.validate()
            gaps.append(gap)

        for dimension_name, canonical_name in SOFT_DIMENSION_GAPS.items():
            signals = dimension_signals.get(dimension_name, [])
            if not signals:
                continue
            average = round(sum(score for _, score in signals) / len(signals))
            if average >= 70:
                continue
            deficit = 100 - average
            state = "practice_weak" if len(signals) >= 2 else "needs_validation"
            gap = LearningGap(
                gap_id=self._gap_id(plan_id, "interview_behavior", canonical_name),
                plan_id=plan_id,
                canonical_name=canonical_name,
                gap_type="interview_behavior",
                coverage_state=state,
                priority_score=_weighted_known(
                    [(None, 45), (deficit, 35), (LEARNABILITY_SCORES["quick"], 20)]
                ),
                learnability="quick",
                confidence=min(90, 50 + len(signals) * 10),
                evaluation_refs=list(dict.fromkeys(identifier for identifier, _ in signals)),
                demand_score=None,
                interview_deficit_score=deficit,
                rationale_codes=["user_practice", f"dimension:{dimension_name}"],
            )
            gap.validate()
            gaps.append(gap)
        return sorted(gaps, key=lambda item: (-item.priority_score, item.gap_id))

    @staticmethod
    def _task_for_gap(plan_id: str, gap: LearningGap, estimated_minutes: int) -> LearningTask:
        now = utc_now_iso()
        if gap.coverage_state in {"practice_weak", "needs_validation"}:
            task_type = "mock_interview"
            title = f"验证并提升：{gap.canonical_name}"
            objective = f"通过真人模拟面试验证并改进{gap.canonical_name}，不把AI示范当作用户能力。"
            steps = ["完成一轮真人作答", "查看六维评分与事实核对", "根据反馈重新组织答案"]
            criteria = ["完成当前岗位要求绑定的真人模拟面试", "关联会话平均分达到75分后进入待确认状态"]
        else:
            task_type = "implementation"
            title = f"补齐并验证：{gap.canonical_name}"
            focus = _learning_metadata(gap.canonical_name)["focus"]
            objective = f"围绕{focus}形成可核验成果，不把计划学习写成已经掌握。"
            steps = ["学习核心概念", "完成可运行练习或小项目", "记录结果与未解决问题"]
            criteria = ["产出可运行或可展示的练习成果", "由用户确认成果是否达到目标"]
        task = LearningTask(
            task_id=f"learning_task_{uuid4().hex}",
            plan_id=plan_id,
            gap_id=gap.gap_id,
            task_type=task_type,
            status="draft",
            title=title,
            objective=objective,
            steps=steps,
            success_criteria=criteria,
            estimated_minutes=estimated_minutes,
            revision=1,
            created_by="system",
            created_at=now,
            updated_at=now,
        )
        task.validate()
        return task

    def _build_tasks(
        self,
        plan_id: str,
        gaps: list[LearningGap],
        *,
        weekly_minutes: int,
        duration_days: int,
    ) -> list[LearningTask]:
        remaining = weekly_minutes * duration_days // 7
        tasks: list[LearningTask] = []
        for gap in gaps:
            if gap.gap_type == "constraint":
                continue
            if gap.coverage_state in {"practice_weak", "needs_validation"}:
                estimate = 45
            else:
                estimate = {
                    "quick": 90,
                    "medium": 180,
                    "long": 300,
                    "unknown": 120,
                }[gap.learnability]
            if estimate > remaining:
                continue
            tasks.append(self._task_for_gap(plan_id, gap, estimate))
            remaining -= estimate
        return tasks

    def create_plan(
        self,
        *,
        profile_id: str = "primary",
        opportunity_id: str = "",
        weekly_minutes: int = 300,
        duration_days: int = 14,
        created_by: str = "user",
    ) -> dict[str, Any]:
        if created_by not in {"user", "system", "codex"}:
            raise ValueError("学习计划创建者无效")
        if not 30 <= weekly_minutes <= 10_080:
            raise ValueError("每周学习时间必须在30到10080分钟之间")
        if not 1 <= duration_days <= 365:
            raise ValueError("学习计划周期必须在1到365天之间")
        snapshot = self._input_snapshot(
            profile_id=profile_id,
            opportunity_id=opportunity_id,
            weekly_minutes=weekly_minutes,
            duration_days=duration_days,
        )
        now = utc_now_iso()
        plan = LearningPlan(
            plan_id=f"learning_plan_{uuid4().hex}",
            profile_id=profile_id.strip(),
            opportunity_id=opportunity_id.strip(),
            source_session_ids=[
                item["session"].session_id for item in snapshot["sessions"]
            ],
            status="draft",
            input_fingerprint=str(snapshot["fingerprint"]),
            policy_version=LEARNING_POLICY_VERSION,
            weekly_minutes=weekly_minutes,
            duration_days=duration_days,
            revision=1,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        gaps = self._build_gaps(
            plan_id=plan.plan_id,
            profile_id=plan.profile_id,
            requirements=list(snapshot["requirements"]),
            sessions=list(snapshot["sessions"]),
        )
        tasks = self._build_tasks(
            plan.plan_id,
            gaps,
            weekly_minutes=weekly_minutes,
            duration_days=duration_days,
        )
        self.repository.create(plan, gaps, tasks)
        return self.get_plan(plan.plan_id)

    def freshness(self, plan_id: str) -> dict[str, Any]:
        plan = self.repository.get_plan(plan_id)
        if plan is None:
            raise ValueError("学习计划不存在")
        snapshot = self._input_snapshot(
            profile_id=plan.profile_id,
            opportunity_id=plan.opportunity_id,
            weekly_minutes=plan.weekly_minutes,
            duration_days=plan.duration_days,
        )
        current = str(snapshot["fingerprint"])
        return {
            "state": "current" if current == plan.input_fingerprint else "stale",
            "current": current == plan.input_fingerprint,
            "storedFingerprint": plan.input_fingerprint,
            "currentFingerprint": current,
            "currentSourceSessionIds": [
                item["session"].session_id for item in snapshot["sessions"]
            ],
        }

    def get_plan(self, plan_id: str) -> dict[str, Any]:
        plan = self.repository.get_plan(plan_id)
        if plan is None:
            raise ValueError("学习计划不存在")
        return {
            "plan": plan.to_dict(),
            "freshness": self.freshness(plan.plan_id),
            "gaps": [item.to_dict() for item in self.repository.list_gaps(plan.plan_id)],
            "tasks": [item.to_dict() for item in self.repository.list_tasks(plan.plan_id)],
            "attempts": [
                item.to_dict()
                for item in self.repository.list_attempts(plan_id=plan.plan_id)
            ],
            "liveExternalWritesEnabled": False,
        }

    def submit_codex_task_proposal(
        self,
        *,
        plan_id: str,
        gap_id: str,
        task_type: str,
        title: str,
        objective: str,
        steps: list[str],
        success_criteria: list[str],
        estimated_minutes: int,
        expected_plan_revision: int,
    ) -> dict[str, Any]:
        plan = self.repository.get_plan(plan_id)
        if plan is None:
            raise ValueError("学习计划不存在")
        if plan.status != "draft":
            raise ValueError("Codex只能向草稿计划提交任务提案")
        if not self.freshness(plan.plan_id)["current"]:
            raise ValueError("学习计划输入已经变化，请重新生成计划")
        gap = self.repository.get_gap(gap_id)
        if gap is None or gap.plan_id != plan.plan_id:
            raise ValueError("学习缺口不属于当前计划")
        if gap.gap_type == "constraint":
            raise ValueError("硬约束不能转换成短期学习任务")
        existing_minutes = sum(
            item.estimated_minutes for item in self.repository.list_tasks(plan.plan_id)
        )
        capacity = plan.weekly_minutes * plan.duration_days // 7
        if existing_minutes + estimated_minutes > capacity:
            raise ValueError("Codex任务提案超过用户设定的学习时间预算")
        now = utc_now_iso()
        task = LearningTask(
            task_id=f"learning_task_{uuid4().hex}",
            plan_id=plan.plan_id,
            gap_id=gap.gap_id,
            task_type=task_type,
            status="draft",
            title=title.strip(),
            objective=objective.strip(),
            steps=list(steps),
            success_criteria=list(success_criteria),
            estimated_minutes=estimated_minutes,
            revision=1,
            created_by="codex",
            created_at=now,
            updated_at=now,
        )
        self.repository.insert_codex_task(
            task,
            expected_plan_revision=expected_plan_revision,
        )
        return self.get_plan(plan.plan_id)

    def activate_plan(
        self,
        plan_id: str,
        *,
        expected_revision: int,
        actor: str,
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("只有用户可以激活学习计划")
        plan = self.repository.get_plan(plan_id)
        if plan is None:
            raise ValueError("学习计划不存在")
        if not self.freshness(plan.plan_id)["current"]:
            raise ValueError("学习计划输入已经变化，请重新生成计划")
        if not self.repository.list_tasks(plan.plan_id):
            raise ValueError("学习计划没有可执行任务，不能激活")
        now = utc_now_iso()
        updated = replace(
            plan,
            status="active",
            revision=plan.revision + 1,
            updated_at=now,
            activated_at=now,
        )
        self.repository.activate(updated, expected_revision=expected_revision)
        return self.get_plan(plan.plan_id)

    def complete_plan(
        self,
        plan_id: str,
        *,
        expected_revision: int,
        actor: str,
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("只有用户可以确认学习计划完成")
        plan = self.repository.get_plan(plan_id)
        if plan is None:
            raise ValueError("学习计划不存在")
        if plan.status != "active":
            raise ValueError("只有进行中的学习计划可以完成")
        if not self.freshness(plan.plan_id)["current"]:
            raise ValueError("学习计划输入已经变化，请重新生成计划")
        open_tasks = [
            item
            for item in self.repository.list_tasks(plan.plan_id)
            if item.status not in {"completed", "cancelled"}
        ]
        if open_tasks:
            raise ValueError("学习计划仍有未完成任务")
        now = utc_now_iso()
        updated = replace(
            plan,
            status="completed",
            revision=plan.revision + 1,
            updated_at=now,
            completed_at=now,
        )
        updated.validate()
        with self.career_repository._connection() as connection:
            result = connection.execute(
                """
                UPDATE learning_plans
                SET status = ?, revision = ?, updated_at = ?, completed_at = ?
                WHERE plan_id = ? AND revision = ? AND status = 'active'
                """,
                (
                    updated.status,
                    updated.revision,
                    updated.updated_at,
                    updated.completed_at,
                    updated.plan_id,
                    expected_revision,
                ),
            )
            if result.rowcount != 1:
                raise ValueError("学习计划已变化，请刷新后重试")
        return self.get_plan(plan.plan_id)

    def complete_task(
        self,
        task_id: str,
        *,
        expected_revision: int,
        actor: str,
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("只有用户可以确认学习任务完成")
        task = self.repository.get_task(task_id)
        if task is None:
            raise ValueError("学习任务不存在")
        if task.status not in {"active", "evidence_ready"}:
            raise ValueError("只有进行中或已有证据的任务可以确认完成")
        plan = self.repository.get_plan(task.plan_id)
        if plan is None or plan.status != "active":
            raise ValueError("学习计划尚未激活")
        if not self.freshness(plan.plan_id)["current"]:
            raise ValueError("学习计划输入已经变化，请重新生成计划")
        now = utc_now_iso()
        updated = replace(
            task,
            status="completed",
            revision=task.revision + 1,
            updated_at=now,
            completed_at=now,
        )
        self.repository.save_task(updated, expected_revision=expected_revision)
        return updated.to_dict()

    def record_practice_attempt(
        self,
        *,
        task_id: str,
        source_session_id: str,
        expected_task_revision: int,
        created_by: str = "user",
    ) -> dict[str, Any]:
        if created_by not in {"user", "system", "codex"}:
            raise ValueError("学习尝试创建者无效")
        task = self.repository.get_task(task_id)
        if task is None:
            raise ValueError("学习任务不存在")
        if task.task_type != "mock_interview":
            raise ValueError("只有模拟面试任务可以关联面试会话")
        if task.status not in {"active", "evidence_ready"}:
            raise ValueError("任务尚未激活或已经结束")
        plan = self.repository.get_plan(task.plan_id)
        if plan is None or plan.status != "active":
            raise ValueError("学习计划尚未激活")
        if not self.freshness(plan.plan_id)["current"]:
            raise ValueError("学习计划输入已经变化，请重新生成计划")
        scope_ids = {
            str(item.opportunity_id)
            for item in self._scope_opportunities(plan.profile_id, plan.opportunity_id)
        }
        sessions = {
            item["session"].session_id: item
            for item in self._completed_current_user_sessions(scope_ids)
        }
        source = sessions.get(source_session_id.strip())
        if source is None:
            raise ValueError("只能关联当前、已完成的真人练习会话")
        average_score = int(source["report"].average_score)
        result = "evidence_ready" if average_score >= 75 else "needs_practice"
        content_hash = semantic_fingerprint(
            {
                "taskId": task.task_id,
                "sessionId": source_session_id.strip(),
                "evaluationsFingerprint": source["report"].evaluations_fingerprint,
                "averageScore": average_score,
                "result": result,
            }
        )
        attempt = LearningAttempt(
            attempt_id=f"learning_attempt_{uuid4().hex}",
            task_id=task.task_id,
            source_session_id=source_session_id.strip(),
            result=result,
            content_hash=content_hash,
            created_by=created_by,
        )
        task_update = None
        if result == "evidence_ready" and task.status != "evidence_ready":
            task_update = replace(
                task,
                status="evidence_ready",
                revision=task.revision + 1,
                updated_at=utc_now_iso(),
            )
        saved = self.repository.add_attempt(
            attempt,
            task_update=task_update,
            expected_task_revision=expected_task_revision,
        )
        return {
            "attempt": saved.to_dict(),
            "task": self.repository.get_task(task.task_id).to_dict(),
            "userConfirmationStillRequired": True,
        }
