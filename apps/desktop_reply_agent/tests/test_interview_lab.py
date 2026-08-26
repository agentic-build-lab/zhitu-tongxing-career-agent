from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import (
    CompanyResearchEvidence,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.interview_lab import InterviewLabRepository, InterviewLabService
from desktop_reply_agent.interview_models import (
    INTERVIEW_SCORE_WEIGHTS,
    InterviewReasonerSelection,
    calculate_interview_score,
)


def _install_interview_tables(repository: CareerRepository) -> None:
    # Production DDL belongs to CareerRepository's schema-v10 migration. Tests
    # install the exact contract locally so this domain module stays isolated.
    with repository._connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS interview_sessions (
                session_id TEXT PRIMARY KEY,
                opportunity_id TEXT NOT NULL,
                mode TEXT NOT NULL,
                status TEXT NOT NULL,
                revision INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                FOREIGN KEY(opportunity_id) REFERENCES job_opportunities(opportunity_id)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_interview_sessions_opportunity
            ON interview_sessions(opportunity_id, updated_at DESC);

            CREATE TABLE IF NOT EXISTS interview_questions (
                question_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                ordinal INTEGER NOT NULL,
                parent_question_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES interview_sessions(session_id)
                    ON DELETE CASCADE,
                UNIQUE(session_id, ordinal)
            );

            CREATE TABLE IF NOT EXISTS interview_turns (
                turn_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                question_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                speaker TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES interview_sessions(session_id)
                    ON DELETE CASCADE,
                FOREIGN KEY(question_id) REFERENCES interview_questions(question_id)
                    ON DELETE CASCADE,
                UNIQUE(session_id, sequence)
            );

            CREATE TABLE IF NOT EXISTS interview_evaluations (
                evaluation_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                question_id TEXT NOT NULL,
                answer_turn_id TEXT NOT NULL,
                total_score INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES interview_sessions(session_id)
                    ON DELETE CASCADE,
                FOREIGN KEY(question_id) REFERENCES interview_questions(question_id)
                    ON DELETE CASCADE,
                FOREIGN KEY(answer_turn_id) REFERENCES interview_turns(turn_id)
                    ON DELETE CASCADE,
                UNIQUE(answer_turn_id)
            );

            CREATE TABLE IF NOT EXISTS interview_session_reports (
                report_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL UNIQUE,
                evaluations_fingerprint TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES interview_sessions(session_id)
                    ON DELETE CASCADE
            );
            """
        )


def _repository(path: Path, *, with_tables: bool = True) -> CareerRepository:
    repository = CareerRepository(path)
    if with_tables:
        _install_interview_tables(repository)
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_interview",
            company_name="示例机器人公司",
            job_title="智能体应用工程师",
            city="北京",
            salary_text="20-30K",
            employment_type="全职",
            jd_text=(
                "负责智能体工作流、工具调用、评测与安全边界设计；"
                "要求熟悉Python、自动化测试、结构化模型输出和故障降级。"
            ),
            role_responsibilities="设计可审计的AI Agent工作流并完成离线评测。",
            recruiter_name="不应进入面试模型上下文",
        )
    )
    repository.replace_job_requirements(
        "job_interview",
        [
            JobRequirement(
                requirement_id="requirement_python",
                opportunity_id="job_interview",
                category="skill",
                canonical_name="Python",
                requirement_text="熟悉Python与自动化测试",
                importance="required",
                learnability="medium",
            )
        ],
    )
    evidence = CandidateEvidenceService(repository)
    interview_draft = evidence.create_draft(
        evidence_type="project",
        title="桌面自动回复助手",
        technical_stack=["Python", "OCR"],
        claims=[
            {
                "claimType": "achievement",
                "statement": "完成了可审计的桌面自动回复工作流",
                "skills": ["Python"],
                "metrics": ["478项测试"],
                "sourceRef": "C:/private/project/report.md",
                "useScopes": ["analysis", "interview"],
            }
        ],
    )
    evidence.confirm(
        interview_draft["record"]["evidence_id"],
        expected_version=interview_draft["record"]["version"],
    )
    analysis_only = evidence.create_draft(
        evidence_type="other",
        title="只供内部分析",
        retrospective="仅用于验证用途隔离",
        claims=[
            {
                "claimType": "other",
                "statement": "这条内容不能用于面试回答",
                "useScopes": ["analysis"],
            }
        ],
    )
    evidence.confirm(
        analysis_only["record"]["evidence_id"],
        expected_version=analysis_only["record"]["version"],
    )
    profile = repository.load_profile()
    profile.projects = "旧画像里未经结构化确认的秘密项目"
    profile.personal_constraints = "私密限制"
    repository.save_profile(profile)
    return repository


class FakeInterviewReasoner:
    def __init__(
        self,
        name: str,
        *,
        invalid_question_ref: bool = False,
        invalid_answer_ref: bool = False,
        fail_questions: bool = False,
    ) -> None:
        self.name = name
        self.invalid_question_ref = invalid_question_ref
        self.invalid_answer_ref = invalid_answer_ref
        self.fail_questions = fail_questions
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def generate_question_set(
        self,
        *,
        context: dict[str, Any],
        request: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        self.calls.append(("questions", {"context": context, "model": model}))
        if self.fail_questions:
            raise RuntimeError("模拟模型超时")
        refs = context["validReferences"]
        claim_ref = (
            "unknown_claim"
            if self.invalid_question_ref
            else refs["candidateClaimIds"][0]
        )
        return {
            "questions": [
                {
                    "questionType": "project_deep_dive",
                    "questionText": f"第{index}题：请介绍该项目中的个人贡献。",
                    "difficulty": request["difficulty"],
                    "competencyTags": ["项目表达"],
                    "requirementRefs": [refs["requirementIds"][0]],
                    "candidateClaimRefs": [claim_ref],
                    "researchEvidenceRefs": [],
                    "rubric": {"expectedPoints": ["背景", "行动", "结果"]},
                    "expectedMinutes": 3,
                }
                for index in range(1, request["questionCount"] + 1)
            ]
        }

    def generate_candidate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "answer",
                {"context": context, "question": question, "model": model},
            )
        )
        claim_ids = context["validReferences"]["candidateClaimIds"]
        return {
            "answer": "我完成了可审计的桌面自动回复工作流，并用测试验证关键边界。",
            "usedClaimIds": (
                ["unknown_claim"] if self.invalid_answer_ref else claim_ids[:1]
            ),
            "placeholders": [],
        }

    def evaluate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        answer: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        self.calls.append(("evaluation", {"answer": answer, "model": model}))
        claim_ids = context["validReferences"]["candidateClaimIds"]
        return {
            "dimensionScores": {
                "relevance": 80,
                "structure": 70,
                "technical_accuracy": 90,
                "evidence_quality": 60,
                "clarity": 80,
                "honesty": 100,
            },
            # The service must ignore this provider-owned total.
            "totalScore": 1,
            "strengths": ["回答相关"],
            "weaknesses": ["量化证据仍可更清楚"],
            "missingPoints": ["补充技术取舍"],
            "evidenceFindings": [
                {
                    "excerpt": "可审计的桌面自动回复工作流",
                    "state": "supported",
                    "claimIds": claim_ids[:1],
                    "note": "与已确认声明一致",
                }
            ],
            "pendingConfirmationClaims": ["用户练习中新提到的额外数字"],
            "improvedAnswer": "我负责工作流设计，并用已确认的测试证据说明结果。",
            "improvedAnswerClaimIds": claim_ids[:1],
            "coachingActions": ["用STAR结构重讲一次"],
            "followUpQuestion": "你如何处理失败恢复？",
        }

    def ground_candidate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        draft: dict[str, Any],
        audit: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "grounding",
                {
                    "question": question,
                    "draft": draft,
                    "audit": audit,
                    "model": model,
                },
            )
        )
        claim_ids = context["validReferences"]["candidateClaimIds"]
        return {
            "answer": "我完成了可审计的桌面自动回复工作流，并用测试验证关键边界。",
            "usedClaimIds": claim_ids[:1],
            "removedUnsupportedDetails": [],
        }

    def generate_session_report(
        self,
        *,
        context: dict[str, Any],
        session: dict[str, Any],
        evaluations: list[dict[str, Any]],
        model: str,
    ) -> dict[str, Any]:
        self.calls.append(("report", {"evaluations": evaluations, "model": model}))
        return {
            "summary": "回答真实且技术方向明确，下一步重点补强量化与结构。",
            "recurringIssues": ["结果量化不足"],
            "pendingConfirmationClaims": ["演练中新增的项目数字"],
            "preparationPlan": ["整理三个STAR案例", "复习失败恢复设计"],
            "readiness": "needs_practice",
            # Employer-assessment safety and coverage fields are intentionally
            # hostile: the local service must ignore every provider-owned
            # hiring decision and recompute coverage from persisted references.
            "requirementCoverage": {"coverageRate": 100},
            "humanDecisionRequired": False,
            "automatedHiringDecision": True,
            "recommendation": "hire",
            "evidenceGaps": ["模型建议补充部署证据"],
            "pendingVerification": ["模型建议核验项目角色"],
            "suggestedNextChecks": ["安排一次现场编程"],
        }


class AutomatedHiringDecisionReasoner(FakeInterviewReasoner):
    def generate_session_report(
        self,
        *,
        context: dict[str, Any],
        session: dict[str, Any],
        evaluations: list[dict[str, Any]],
        model: str,
    ) -> dict[str, Any]:
        payload = super().generate_session_report(
            context=context,
            session=session,
            evaluations=evaluations,
            model=model,
        )
        payload["summary"] = "建议录用该候选人。"
        return payload


def _selection(provider: str) -> InterviewReasonerSelection:
    return InterviewReasonerSelection(provider=provider, model=f"{provider}-test-model")


def _service(
    repository: CareerRepository,
    *,
    deepseek: FakeInterviewReasoner | None = None,
    zhipu: FakeInterviewReasoner | None = None,
    codex: FakeInterviewReasoner | None = None,
) -> InterviewLabService:
    return InterviewLabService(
        repository,
        reasoners={
            "deepseek": deepseek or FakeInterviewReasoner("deepseek"),
            "zhipu": zhipu or FakeInterviewReasoner("zhipu"),
            "codex": codex or FakeInterviewReasoner("codex"),
        },
    )


def test_repository_reports_missing_v10_tables_clearly(tmp_path: Path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    with repository._connection() as connection:
        connection.execute("DROP TABLE interview_session_reports")
    with pytest.raises(RuntimeError, match="v10"):
        InterviewLabRepository(repository)


def test_context_contains_only_confirmed_interview_facts(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    service = _service(repository)
    payload = service.create_session(
        opportunity_id="job_interview",
        mode="user_practice",
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    session_id = payload["session"]["session_id"]
    context = service.context_builder.build("job_interview", session_purpose="practice")
    encoded = str(context)

    assert context["candidateFacts"]["claimCount"] == 1
    assert "完成了可审计的桌面自动回复工作流" in encoded
    assert "这条内容不能用于面试回答" not in encoded
    assert "sourceRef" not in encoded
    assert "C:/private" not in encoded
    assert "未经结构化确认的秘密项目" not in encoded
    assert "私密限制" not in encoded
    assert "不应进入面试模型上下文" not in encoded
    assert service.session_freshness(session_id)["current"] is True


def test_user_practice_completes_with_server_owned_score_and_report(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    evaluator = FakeInterviewReasoner("codex")
    service = _service(repository, codex=evaluator)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="user_practice",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    session_id = created["session"]["session_id"]
    generated = service.generate_question_set(session_id)
    question_id = generated["questions"][0]["question_id"]
    assert "rubric" not in generated["questions"][0]

    evidence_count_before = len(CandidateEvidenceService(repository).list())
    answer = service.submit_user_answer(
        session_id,
        question_id,
        "我负责工作流设计，还在演练中提到了一个尚未确认的新数字。",
    )
    evaluation = service.evaluate_answer(session_id, answer["turn_id"])
    expected = calculate_interview_score(
        {
            "relevance": 80,
            "structure": 70,
            "technical_accuracy": 90,
            "evidence_quality": 60,
            "clarity": 80,
            "honesty": 100,
        }
    )
    assert evaluation["total_score"] == expected
    assert evaluation["total_score"] != 1

    completed = service.complete_session(session_id)
    assert completed["session"]["status"] == "completed"
    assert completed["report"]["average_score"] == expected
    assert completed["report"]["dimension_averages"] == evaluation["dimension_scores"]
    assert "用户练习中新提到的额外数字" in completed["report"][
        "pending_confirmation_claims"
    ]
    assert len(CandidateEvidenceService(repository).list()) == evidence_count_before
    assert completed["candidateFactsRemainReadOnly"] is True
    assert completed["liveExternalWritesEnabled"] is False


def test_hr_assessment_uses_real_candidate_answers_and_local_decision_boundary(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    existing = repository.list_job_requirements("job_interview")
    repository.replace_job_requirements(
        "job_interview",
        [
            *existing,
            JobRequirement(
                requirement_id="requirement_system_design",
                opportunity_id="job_interview",
                category="skill",
                canonical_name="系统设计",
                requirement_text="能够设计可恢复的智能体工作流",
                importance="required",
                learnability="medium",
            ),
        ],
    )
    service = _service(repository)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="hr_assessment",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    session_id = created["session"]["session_id"]
    assert created["session"]["session_purpose"] == "actual_interview"
    assert created["assessmentDecisionBoundary"] == {
        "humanDecisionRequired": True,
        "automatedHiringDecision": False,
        "recommendation": "needs_human_review",
        "protectedAttributeInferenceAllowed": False,
    }

    generated = service.generate_question_set(session_id)
    question_id = generated["questions"][0]["question_id"]
    with pytest.raises(ValueError, match="只有AI示范模式"):
        service.generate_ai_answer(session_id, question_id)

    answer = service.submit_user_answer(
        session_id,
        question_id,
        "我先建立失败状态和恢复边界，再用自动化测试验证幂等性。",
    )
    service.evaluate_answer(session_id, answer["turn_id"])
    completed = service.complete_session(session_id)

    report = completed["report"]
    coverage = report["requirement_coverage"]
    assert report["report_type"] == "hr_assessment"
    assert report["readiness"] == ""
    assert report["preparation_plan"] == []
    assert report["human_decision_required"] is True
    assert report["automated_hiring_decision"] is False
    assert report["recommendation"] == "needs_human_review"
    assert "模型建议补充部署证据" in report["evidence_gaps"]
    assert coverage["calculatedLocally"] is True
    assert coverage["totalRequirements"] == 2
    assert coverage["addressedRequirements"] == 1
    assert coverage["coverageRate"] == 50
    assert coverage["requiredCoverageRate"] == 50
    assert len(coverage["notTestedRequiredRequirementIds"]) == 1
    assert {item["coverageState"] for item in coverage["items"]} == {
        "unverified",
        "not_tested",
    }
    assert completed["assessmentDecisionBoundary"]["automatedHiringDecision"] is False


def test_hr_assessment_rejects_model_narrative_that_makes_hiring_decision(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    evaluator = AutomatedHiringDecisionReasoner("codex")
    service = _service(repository, codex=evaluator)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="hr_assessment",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    session_id = created["session"]["session_id"]
    generated = service.generate_question_set(session_id)
    answer = service.submit_user_answer(
        session_id,
        generated["questions"][0]["question_id"],
        "我会先构造失败注入测试，再核对恢复后的状态一致性。",
    )
    service.evaluate_answer(session_id, answer["turn_id"])

    with pytest.raises(ValueError, match="自动录用或淘汰建议"):
        service.complete_session(session_id)

    snapshot = service.get_session(session_id)
    assert snapshot["session"]["status"] == "active"
    assert snapshot["report"] is None


def test_paused_session_rejects_service_level_continuation(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    service = _service(repository)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="user_practice",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    generated = service.generate_question_set(created["session"]["session_id"])
    service.pause_session(created["session"]["session_id"])

    with pytest.raises(ValueError, match="已暂停"):
        service.submit_user_answer(
            created["session"]["session_id"],
            generated["questions"][0]["question_id"],
            "这条回答不应在暂停期间写入。",
        )

    resumed = service.resume_session(created["session"]["session_id"])
    assert resumed["session"]["status"] == "active"
    answer = service.submit_user_answer(
        created["session"]["session_id"],
        generated["questions"][0]["question_id"],
        "恢复后可以继续提交本人回答。",
    )
    assert answer["speaker"] == "user_candidate"


def test_ai_demonstration_uses_three_independent_reasoners(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    interviewer = FakeInterviewReasoner("deepseek")
    candidate = FakeInterviewReasoner("zhipu")
    evaluator = FakeInterviewReasoner("codex")
    service = _service(
        repository,
        deepseek=interviewer,
        zhipu=candidate,
        codex=evaluator,
    )
    created = service.create_session(
        opportunity_id="job_interview",
        mode="ai_demonstration",
        question_count=2,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    result = service.run_ai_demonstration(created["session"]["session_id"])

    assert result["session"]["status"] == "completed"
    assert len(result["questions"]) == 2
    assert len(result["turns"]) == 2
    assert len(result["evaluations"]) == 2
    assert [name for name, _payload in interviewer.calls] == ["questions"]
    assert [name for name, _payload in candidate.calls] == ["answer", "answer"]
    assert [name for name, _payload in evaluator.calls] == [
        "evaluation",
        "evaluation",
        "evaluation",
        "evaluation",
        "report",
    ]
    candidate_question = candidate.calls[0][1]["question"]
    assert "rubric" not in candidate_question


def test_ai_answer_with_unconfirmed_specifics_is_replaced_by_grounded_fallback(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")

    class UnsupportedSpecificsCandidate(FakeInterviewReasoner):
        def generate_candidate_answer(self, **kwargs) -> dict[str, Any]:
            payload = super().generate_candidate_answer(**kwargs)
            payload["answer"] = "我维护过100节点Kubernetes生产集群。"
            return payload

    class GroundingEvaluator(FakeInterviewReasoner):
        def evaluate_answer(self, **kwargs) -> dict[str, Any]:
            payload = super().evaluate_answer(**kwargs)
            payload["evidenceFindings"] = [
                {
                    "excerpt": "100节点Kubernetes生产集群",
                    "state": "pending_confirmation",
                    "claimIds": [],
                    "note": "已确认事实中没有该经历",
                }
            ]
            return payload

    service = _service(
        repository,
        zhipu=UnsupportedSpecificsCandidate("zhipu"),
        codex=GroundingEvaluator("codex"),
    )
    created = service.create_session(
        opportunity_id="job_interview",
        mode="ai_demonstration",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    generated = service.generate_question_set(created["session"]["session_id"])

    answer = service.generate_ai_answer(
        created["session"]["session_id"],
        generated["questions"][0]["question_id"],
    )

    assert "100节点" not in answer["content"]
    assert "Kubernetes生产集群" not in answer["content"]
    assert "不想补写未确认的信息" in answer["content"]


def test_grounding_rewrite_cannot_introduce_a_new_numeric_threshold(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")

    class NumericCandidate(FakeInterviewReasoner):
        def generate_candidate_answer(self, **kwargs) -> dict[str, Any]:
            payload = super().generate_candidate_answer(**kwargs)
            payload["answer"] = "我会设置95%的发布门槛。"
            return payload

        def ground_candidate_answer(self, **kwargs) -> dict[str, Any]:
            context = kwargs["context"]
            return {
                "answer": "如果遇到这类场景，我会设置90%的发布门槛。",
                "usedClaimIds": context["validReferences"][
                    "candidateClaimIds"
                ][:1],
                "removedUnsupportedDetails": ["95%"],
            }

    class LiteralBlindEvaluator(FakeInterviewReasoner):
        def evaluate_answer(self, **kwargs) -> dict[str, Any]:
            payload = super().evaluate_answer(**kwargs)
            payload["evidenceFindings"] = []
            return payload

    service = _service(
        repository,
        zhipu=NumericCandidate("zhipu"),
        codex=LiteralBlindEvaluator("codex"),
    )
    created = service.create_session(
        opportunity_id="job_interview",
        mode="ai_demonstration",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    generated = service.generate_question_set(created["session"]["session_id"])

    answer = service.generate_ai_answer(
        created["session"]["session_id"],
        generated["questions"][0]["question_id"],
    )

    assert "95%" not in answer["content"]
    assert "90%" not in answer["content"]
    assert "不想补写未确认的信息" in answer["content"]


def test_hypothesis_marker_in_evaluator_note_cannot_excuse_past_claim() -> None:
    assert (
        InterviewLabService._finding_is_disclosed_hypothesis(
            {
                "state": "pending_confirmation",
                "excerpt": "我亲自处理了生产事故",
                "note": "这是合理推断，但没有候选人事实支持",
            },
            question_text="请说明你亲自负责过的生产事故。",
        )
        is False
    )


def test_future_design_question_accepts_explicit_proposal_boundary() -> None:
    assert (
        InterviewLabService._finding_is_disclosed_hypothesis(
            {
                "state": "pending_confirmation",
                "excerpt": "我会按业务基线确定容量阈值",
                "note": "这是未来方案",
            },
            question_text="假设大型客户需要私有化部署，你会如何设计？",
        )
        is True
    )


def test_transparently_hypothetical_correction_is_kept_as_coaching_answer(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")

    class HypotheticalCandidate(FakeInterviewReasoner):
        def generate_candidate_answer(self, **kwargs) -> dict[str, Any]:
            payload = super().generate_candidate_answer(**kwargs)
            payload["answer"] = "我亲自维护过100节点生产集群。"
            return payload

        def ground_candidate_answer(self, **kwargs) -> dict[str, Any]:
            context = kwargs["context"]
            return {
                "answer": (
                    "我没有已确认的生产集群经历。"
                    "如果遇到这类场景，我会先核对监控指标；"
                    "这只是通用分析，并非我的实际经历。"
                ),
                "usedClaimIds": context["validReferences"][
                    "candidateClaimIds"
                ][:1],
                "removedUnsupportedDetails": ["100节点"],
            }

    class HypothesisAwareEvaluator(FakeInterviewReasoner):
        def evaluate_answer(self, **kwargs) -> dict[str, Any]:
            payload = super().evaluate_answer(**kwargs)
            answer_text = str(kwargs["answer"].get("content", ""))
            if "100节点" in answer_text:
                payload["evidenceFindings"] = [
                    {
                        "excerpt": "100节点生产集群",
                        "state": "pending_confirmation",
                        "claimIds": [],
                        "note": "已确认事实中没有该经历",
                    }
                ]
            else:
                payload["evidenceFindings"] = [
                    {
                        "excerpt": "如果遇到这类场景，我会先核对监控指标",
                        "state": "pending_confirmation",
                        "claimIds": [],
                        "note": "假设性通用分析，未声称亲历",
                    }
                ]
            return payload

    service = _service(
        repository,
        zhipu=HypotheticalCandidate("zhipu"),
        codex=HypothesisAwareEvaluator("codex"),
    )
    created = service.create_session(
        opportunity_id="job_interview",
        mode="ai_demonstration",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    generated = service.generate_question_set(created["session"]["session_id"])

    answer = service.generate_ai_answer(
        created["session"]["session_id"],
        generated["questions"][0]["question_id"],
    )

    assert "100节点" not in answer["content"]
    assert "如果遇到这类场景" in answer["content"]
    assert "并非我的实际经历" in answer["content"]
    assert "不想补写未确认的信息" not in answer["content"]


def test_company_aware_answer_persists_separate_reference_types(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    repository.save_research_evidence(
        CompanyResearchEvidence(
            evidence_id="research_dify_platform",
            opportunity_id="job_interview",
            category="product",
            source_url="https://github.com/langgenius/dify",
            source_title="Dify official repository",
            summary="Dify combines agent workflow, RAG, model management and observability.",
            confidence=95,
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    )

    class CompanyAwareCandidate(FakeInterviewReasoner):
        def generate_candidate_answer(self, **kwargs) -> dict[str, Any]:
            context = kwargs["context"]
            return {
                "answer": (
                    "我完成了可审计的桌面自动回复工作流。"
                    "结合Dify公开的Agent工作流、RAG和可观测能力，"
                    "如果负责这个岗位，我会优先验证生产链路的可追踪性。"
                ),
                "usedClaimIds": context["validReferences"]["candidateClaimIds"][:1],
                "usedRequirementIds": ["requirement_python"],
                "usedResearchEvidenceIds": ["research_dify_platform"],
                "placeholders": [],
            }

    class ReferenceAwareEvaluator(FakeInterviewReasoner):
        def evaluate_answer(self, **kwargs) -> dict[str, Any]:
            payload = super().evaluate_answer(**kwargs)
            payload["evidenceFindings"] = [
                {
                    "excerpt": "Dify公开的Agent工作流、RAG和可观测能力",
                    "state": "supported",
                    "claimIds": [],
                    "requirementIds": ["requirement_python"],
                    "researchEvidenceIds": ["research_dify_platform"],
                    "note": "企业判断与候选人经历保持分离",
                }
            ]
            return payload

    service = _service(
        repository,
        zhipu=CompanyAwareCandidate("zhipu"),
        codex=ReferenceAwareEvaluator("codex"),
    )
    created = service.create_session(
        opportunity_id="job_interview",
        mode="ai_demonstration",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    generated = service.generate_question_set(created["session"]["session_id"])
    answer = service.generate_ai_answer(
        created["session"]["session_id"],
        generated["questions"][0]["question_id"],
    )

    assert answer["used_requirement_ids"] == ["requirement_python"]
    assert answer["used_research_evidence_ids"] == ["research_dify_platform"]
    evaluation = service.evaluate_answer(
        created["session"]["session_id"],
        answer["turn_id"],
    )
    assert evaluation["evidence_findings"][0]["requirementIds"] == [
        "requirement_python"
    ]
    assert evaluation["evidence_findings"][0]["researchEvidenceIds"] == [
        "research_dify_platform"
    ]


def test_company_aware_answer_rejects_unknown_research_reference(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")

    class InvalidResearchCandidate(FakeInterviewReasoner):
        def generate_candidate_answer(self, **kwargs) -> dict[str, Any]:
            payload = super().generate_candidate_answer(**kwargs)
            payload["usedResearchEvidenceIds"] = ["research_not_in_context"]
            return payload

    service = _service(
        repository,
        zhipu=InvalidResearchCandidate("zhipu"),
    )
    created = service.create_session(
        opportunity_id="job_interview",
        mode="ai_demonstration",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    generated = service.generate_question_set(created["session"]["session_id"])

    with pytest.raises(ValueError, match="research_not_in_context"):
        service.generate_ai_answer(
            created["session"]["session_id"],
            generated["questions"][0]["question_id"],
        )

    assert service.get_session(created["session"]["session_id"])["turns"] == []


def test_invalid_question_fact_reference_leaves_session_unchanged(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    bad = FakeInterviewReasoner("deepseek", invalid_question_ref=True)
    service = _service(repository, deepseek=bad)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="user_practice",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    session_id = created["session"]["session_id"]

    with pytest.raises(ValueError, match="unknown_claim"):
        service.generate_question_set(session_id)

    unchanged = service.get_session(session_id)
    assert unchanged["session"]["revision"] == 1
    assert unchanged["questions"] == []


def test_model_failure_does_not_persist_partial_question_set(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    failing = FakeInterviewReasoner("deepseek", fail_questions=True)
    service = _service(repository, deepseek=failing)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="user_practice",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    session_id = created["session"]["session_id"]

    with pytest.raises(RuntimeError, match="模拟模型超时"):
        service.generate_question_set(session_id)

    assert service.get_session(session_id)["questions"] == []
    assert service.get_session(session_id)["session"]["revision"] == 1


def test_invalid_ai_answer_fact_reference_is_rejected_without_turn(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    candidate = FakeInterviewReasoner("zhipu", invalid_answer_ref=True)
    service = _service(repository, zhipu=candidate)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="ai_demonstration",
        question_count=1,
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    generated = service.generate_question_set(created["session"]["session_id"])
    session_id = created["session"]["session_id"]

    with pytest.raises(ValueError, match="unknown_claim"):
        service.generate_ai_answer(session_id, generated["questions"][0]["question_id"])

    assert service.get_session(session_id)["turns"] == []


def test_operational_job_change_does_not_stale_but_jd_change_does(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    service = _service(repository)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="user_practice",
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    session_id = created["session"]["session_id"]
    opportunity = repository.get_opportunity("job_interview")
    assert opportunity is not None

    repository.upsert_opportunity(replace(opportunity, recruiter_name="另一位HR"))
    assert service.session_freshness(session_id)["current"] is True

    current = repository.get_opportunity("job_interview")
    assert current is not None
    repository.upsert_opportunity(
        replace(current, jd_text=current.jd_text + "新增：要求熟悉分布式评测。")
    )
    freshness = service.session_freshness(session_id)
    assert freshness["state"] == "stale"
    assert "opportunity_source_fingerprint" in freshness["changedBindings"]
    with pytest.raises(ValueError, match="创建新面试会话"):
        service.generate_question_set(session_id)


def test_actual_interview_session_stales_on_new_round_event(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    service = _service(repository)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="user_practice",
        session_purpose="actual_interview",
        round_type="technical",
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    session_id = created["session"]["session_id"]
    repository.add_event(
        "job_interview",
        "interview_round_updated",
        "新增二面安排",
        occurred_at="2030-01-01T00:00:00+00:00",
    )

    freshness = service.session_freshness(session_id)
    assert freshness["state"] == "stale"
    assert freshness["changedBindings"] == ["stage_baseline"]


def test_session_revision_uses_optimistic_concurrency(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    service = _service(repository)
    created = service.create_session(
        opportunity_id="job_interview",
        mode="user_practice",
        interviewer_reasoner=_selection("deepseek"),
        candidate_reasoner=_selection("zhipu"),
        evaluator_reasoner=_selection("codex"),
    )
    session = service.repository.get_session(created["session"]["session_id"])
    assert session is not None
    first = replace(session, status="paused", revision=2)
    service.repository.update_session(first, expected_revision=1)
    stale = replace(session, status="active", revision=2)

    with pytest.raises(RuntimeError, match="其他操作更新"):
        service.repository.update_session(stale, expected_revision=1)


def test_score_contract_requires_all_six_dimensions() -> None:
    assert sum(INTERVIEW_SCORE_WEIGHTS.values()) == 100
    with pytest.raises(ValueError, match="缺少"):
        calculate_interview_score({"relevance": 80})
