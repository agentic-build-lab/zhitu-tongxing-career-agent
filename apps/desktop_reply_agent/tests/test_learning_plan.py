from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity, JobRequirement
from desktop_reply_agent.career_search_plan import direction_scope_id
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.interview_lab import InterviewLabService
from desktop_reply_agent.job_requirement_ledger import JobRequirementLedgerService
from desktop_reply_agent.learning_plan import LearningPlanRepository, LearningPlanService


class PracticeReasoner:
    def __init__(self, *, requirement_id: str, score: int) -> None:
        self.requirement_id = requirement_id
        self.score = score

    def generate_question_set(
        self,
        *,
        context: dict[str, Any],
        request: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        del context, model
        return {
            "questions": [
                {
                    "questionType": "technical",
                    "questionText": f"第{index}题：请说明Docker隔离与部署方案。",
                    "difficulty": request["difficulty"],
                    "competencyTags": ["Docker"],
                    "requirementRefs": [self.requirement_id],
                    "candidateClaimRefs": [],
                    "researchEvidenceRefs": [],
                    "rubric": {"expectedPoints": ["隔离", "部署", "验证"]},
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
        del context, question, model
        return {"answer": "这是AI示范回答，不代表用户能力。", "usedClaimIds": []}

    def evaluate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        answer: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        del context, question, answer, model
        return {
            "dimensionScores": {
                "relevance": self.score,
                "structure": self.score,
                "technical_accuracy": self.score,
                "evidence_quality": self.score,
                "clarity": self.score,
                "honesty": self.score,
            },
            "strengths": ["完成作答"],
            "weaknesses": ["仍需训练"],
            "missingPoints": ["验证证据"],
            "evidenceFindings": [],
            "pendingConfirmationClaims": [],
            "improvedAnswer": "改进后的示范答案。",
            "improvedAnswerClaimIds": [],
            "coachingActions": ["重新作答"],
            "followUpQuestion": "如何验证？",
        }

    def generate_session_report(
        self,
        *,
        context: dict[str, Any],
        session: dict[str, Any],
        evaluations: list[dict[str, Any]],
        model: str,
    ) -> dict[str, Any]:
        del context, session, evaluations, model
        return {
            "summary": "本次真人练习已完成。",
            "recurringIssues": ["需要更多验证"],
            "pendingConfirmationClaims": [],
            "preparationPlan": ["继续练习"],
            "readiness": "needs_practice",
        }


def _repository(path: Path, *, profile_has_docker: bool = False) -> CareerRepository:
    repository = CareerRepository(path)
    repository.save_profile(
        CandidateProfile(
            profile_id="primary",
            education="本科",
            major="自动化",
            skills=["Python", *(["Docker"] if profile_has_docker else [])],
            projects="完成Python自动化项目。",
            target_roles=["AI Agent工程师"],
            career_goal="从事AI Agent工程开发",
            preferred_employment_types=["全职"],
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_learning",
            company_name="学习科技",
            job_title="Agent工程师",
            employment_type="全职",
            jd_text="JD_SECRET：要求熟悉Docker，并具备2年以上经验。",
            role_responsibilities="开发Agent服务。",
        )
    )
    repository.replace_job_requirements(
        "job_learning",
        [
            JobRequirement(
                requirement_id="requirement_docker",
                opportunity_id="job_learning",
                category="skill",
                canonical_name="Docker",
                requirement_text="要求熟悉Docker",
                importance="required",
                learnability="quick",
                confidence=95,
            ),
            JobRequirement(
                requirement_id="requirement_experience",
                opportunity_id="job_learning",
                category="experience",
                canonical_name="2年经验",
                requirement_text="具备2年以上经验",
                importance="required",
                learnability="constraint",
                confidence=95,
            ),
        ],
    )
    return repository


def _completed_session(
    repository: CareerRepository,
    *,
    mode: str,
    score: int,
) -> str:
    reasoner = PracticeReasoner(requirement_id="requirement_docker", score=score)
    service = InterviewLabService(repository, reasoners={"codex": reasoner})
    selection = {"provider": "codex", "model": f"score-{score}"}
    snapshot = service.create_session(
        opportunity_id="job_learning",
        mode=mode,
        question_count=2,
        interviewer_reasoner=selection,
        candidate_reasoner=selection,
        evaluator_reasoner=selection,
    )
    session_id = snapshot["session"]["session_id"]
    if mode == "ai_demonstration":
        service.run_ai_demonstration(session_id)
        return session_id
    snapshot = service.generate_question_set(session_id)
    for question in snapshot["questions"]:
        turn = service.submit_user_answer(
            session_id,
            question["question_id"],
            "USER_SECRET：我会先说明现状，再给出验证计划。",
        )
        service.evaluate_answer(session_id, turn["turn_id"])
    service.complete_session(session_id)
    return session_id


def _gap(snapshot: dict[str, Any], canonical_name: str) -> dict[str, Any]:
    return next(
        item for item in snapshot["gaps"] if item["canonical_name"] == canonical_name
    )


def test_only_completed_current_user_practice_contributes_to_gaps(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3", profile_has_docker=True)
    user_session_id = _completed_session(repository, mode="user_practice", score=40)
    ai_session_id = _completed_session(repository, mode="ai_demonstration", score=100)
    draft_reasoner = PracticeReasoner(requirement_id="requirement_docker", score=10)
    draft_service = InterviewLabService(repository, reasoners={"codex": draft_reasoner})
    selection = {"provider": "codex", "model": "unfinished"}
    draft_session_id = draft_service.create_session(
        opportunity_id="job_learning",
        mode="user_practice",
        question_count=1,
        interviewer_reasoner=selection,
        candidate_reasoner=selection,
        evaluator_reasoner=selection,
    )["session"]["session_id"]

    snapshot = LearningPlanService(repository).create_plan(
        opportunity_id="job_learning",
        weekly_minutes=600,
        duration_days=14,
    )
    plan = snapshot["plan"]
    docker_gap = _gap(snapshot, "Docker")

    assert plan["source_session_ids"] == [user_session_id]
    assert ai_session_id not in plan["source_session_ids"]
    assert draft_session_id not in plan["source_session_ids"]
    assert docker_gap["coverage_state"] == "practice_weak"
    assert len(docker_gap["evaluation_refs"]) == 2
    assert docker_gap["interview_deficit_score"] == 60


def test_unknown_interview_signal_is_none_and_hard_constraint_has_no_task(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3")

    snapshot = LearningPlanService(repository).create_plan(
        opportunity_id="job_learning",
        weekly_minutes=300,
        duration_days=14,
    )
    docker_gap = _gap(snapshot, "Docker")
    constraint = _gap(snapshot, "2年经验")

    assert docker_gap["coverage_state"] == "missing_claim"
    assert docker_gap["interview_deficit_score"] is None
    assert docker_gap["priority_score"] == 100
    assert "interview_unknown" in docker_gap["rationale_codes"]
    assert constraint["gap_type"] == "constraint"
    assert constraint["learnability"] == "constraint"
    assert all(task["gap_id"] != constraint["gap_id"] for task in snapshot["tasks"])


def test_responsibility_themes_become_learning_and_validation_tasks(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            skills=["Agent"],
            projects="做过Agent原型，并接入过部署、日志监控。",
            preferred_employment_types=["全职"],
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_responsibility_learning",
            company_name="电力数字化公司",
            job_title="AI应用开发工程师",
            employment_type="全职",
            jd_text=(
                "负责智能体全流程开发，从电力业务需求分析和方案设计到落地，"
                "并保障安全性和稳定性。跟进开发测试、上线部署、协调资源和按期交付。"
            ),
        )
    )
    repository.replace_job_requirements(
        "job_responsibility_learning",
        [
            JobRequirement(
                requirement_id="requirement_agent",
                opportunity_id="job_responsibility_learning",
                category="skill",
                canonical_name="Agent",
                requirement_text="负责智能体全流程开发",
                importance="required",
                learnability="quick",
                confidence=95,
            ),
            JobRequirement(
                requirement_id="requirement_solution",
                opportunity_id="job_responsibility_learning",
                category="responsibility",
                canonical_name="智能体全流程开发",
                requirement_text=(
                    "负责智能体全流程开发，从电力业务需求分析和方案设计到落地，"
                    "并保障安全性和稳定性"
                ),
                importance="required",
                learnability="unknown",
                confidence=95,
            ),
            JobRequirement(
                requirement_id="requirement_delivery",
                opportunity_id="job_responsibility_learning",
                category="responsibility",
                canonical_name="上线与交付",
                requirement_text="跟进开发测试、上线部署、协调资源和按期交付",
                importance="required",
                learnability="unknown",
                confidence=92,
            ),
        ],
    )

    snapshot = LearningPlanService(repository).create_plan(
        opportunity_id="job_responsibility_learning",
        weekly_minutes=600,
        duration_days=14,
    )
    gaps = {item["canonical_name"]: item for item in snapshot["gaps"]}
    tasks = {item["gap_id"]: item for item in snapshot["tasks"]}

    assert "Agent" not in gaps
    assert gaps["Agent系统设计与工作流编排"]["coverage_state"] == (
        "needs_validation"
    )
    assert gaps["生产部署、运维与可观测性"]["coverage_state"] == (
        "needs_validation"
    )
    assert gaps["业务需求分析与解决方案设计"]["coverage_state"] == (
        "missing_claim"
    )
    assert gaps["项目交付与客户协作"]["coverage_state"] == "missing_claim"
    assert "responsibility_theme" in gaps[
        "业务需求分析与解决方案设计"
    ]["rationale_codes"]
    assert tasks[
        gaps["生产部署、运维与可观测性"]["gap_id"]
    ]["task_type"] == "mock_interview"
    assert tasks[
        gaps["业务需求分析与解决方案设计"]["gap_id"]
    ]["task_type"] == "implementation"
    assert "业务目标" in tasks[
        gaps["业务需求分析与解决方案设计"]["gap_id"]
    ]["objective"]


def test_synced_full_jd_feeds_responsibility_and_industry_learning_gaps(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            skills=["Python", "Agent"],
            preferred_employment_types=["全职"],
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_power_agent_full_jd",
            company_name="电力数字化公司",
            job_title="AI应用开发工程师",
            employment_type="全职",
            jd_text=(
                "岗位职责：\n"
                "1. 负责智能体产品全流程开发，从电力业务需求分析、方案设计到实现落地，"
                "并保障生产系统的安全性和稳定性。\n"
                "2. 跟进开发测试和上线部署，协调资源并按期交付。\n"
                "任职要求：\n"
                "1. 本科及以上学历，熟悉Python、大语言模型和Agent开发。\n"
                "2. 具备良好的业务沟通和问题分析能力。"
            ),
        )
    )

    sync_result = JobRequirementLedgerService(repository).sync_opportunity(
        "job_power_agent_full_jd"
    )
    snapshot = LearningPlanService(repository).create_plan(
        opportunity_id="job_power_agent_full_jd",
        weekly_minutes=900,
        duration_days=14,
    )
    requirements = sync_result["requirements"]
    gaps = {item["canonical_name"]: item for item in snapshot["gaps"]}

    assert any(
        item["category"] == "skill"
        and item["canonical_name"] == "电力行业基础"
        for item in requirements
    )
    assert any(item["category"] == "responsibility" for item in requirements)
    assert "电力行业基础" in gaps
    assert gaps["电力行业基础"]["coverage_state"] == "missing_claim"
    assert "业务需求分析与解决方案设计" in gaps
    assert "生产部署、运维与可观测性" in gaps
    assert "项目交付与客户协作" in gaps
    assert "responsibility_theme" in gaps[
        "业务需求分析与解决方案设计"
    ]["rationale_codes"]


def test_only_confirmed_candidate_evidence_suppresses_responsibility_gap(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_agent_workflow_evidence",
            company_name="智能应用公司",
            job_title="Agent工程师",
            employment_type="全职",
            jd_text="岗位职责：负责搭建多智能体工作流和工具调用编排。",
        )
    )
    repository.replace_job_requirements(
        "job_agent_workflow_evidence",
        [
            JobRequirement(
                requirement_id="requirement_agent_workflow_evidence",
                opportunity_id="job_agent_workflow_evidence",
                category="responsibility",
                canonical_name="多智能体工作流搭建",
                requirement_text="负责搭建多智能体工作流和工具调用编排",
                importance="required",
                learnability="unknown",
                confidence=95,
            )
        ],
    )
    evidence_service = CandidateEvidenceService(repository)
    draft = evidence_service.create_draft(
        evidence_type="project",
        title="多智能体工作流项目",
        objective="验证候选人是否具备智能体工作流设计能力",
        claims=[
            {
                "claim_type": "responsibility",
                "statement": "负责多智能体工作流设计、工具调用编排与异常恢复",
                "skills": ["Agent系统设计与工作流编排"],
                "use_scopes": ["analysis"],
            }
        ],
    )

    draft_plan = LearningPlanService(repository).create_plan(
        opportunity_id="job_agent_workflow_evidence",
        weekly_minutes=300,
        duration_days=7,
    )
    draft_gap = _gap(draft_plan, "Agent系统设计与工作流编排")

    assert draft_gap["coverage_state"] == "missing_claim"
    assert draft_gap["candidate_claim_refs"] == []

    confirmed = evidence_service.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
        actor="user",
    )
    confirmed_plan = LearningPlanService(repository).create_plan(
        opportunity_id="job_agent_workflow_evidence",
        weekly_minutes=300,
        duration_days=7,
    )

    assert confirmed["record"]["status"] == "user_confirmed"
    assert all(
        item["canonical_name"] != "Agent系统设计与工作流编排"
        for item in confirmed_plan["gaps"]
    )


def test_direction_plan_uses_job_frequency_in_demand_priority(tmp_path: Path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            preferred_employment_types=["全职"],
        )
    )
    for index in range(1, 7):
        job_id = f"job_{index}"
        repository.upsert_opportunity(
            JobOpportunity(
                opportunity_id=job_id,
                company_name=f"公司{index}",
                job_title="AI应用工程师",
                employment_type="全职",
                jd_text="负责AI应用服务开发并完成部署验证。",
                search_direction_ids=["ai_software"],
                search_directions=["AI应用与软件工程"],
            )
        )
        repository.replace_job_requirements(
            job_id,
            [
                JobRequirement(
                    requirement_id=f"requirement_{job_id}",
                    opportunity_id=job_id,
                    category="skill",
                    canonical_name="Docker" if index <= 5 else "Git",
                    requirement_text=(
                        "要求熟悉Docker容器化部署"
                        if index <= 5
                        else "要求熟悉Git协作"
                    ),
                    importance="required",
                    learnability="quick",
                    confidence=95,
                )
            ],
        )

    snapshot = LearningPlanService(repository).create_plan(
        opportunity_id=direction_scope_id("ai_software"),
        weekly_minutes=600,
        duration_days=14,
    )
    docker = _gap(snapshot, "Docker")
    git = _gap(snapshot, "Git")

    assert snapshot["plan"]["opportunity_id"] == "direction:ai_software"
    assert docker["demand_job_count"] == 5
    assert docker["demand_company_count"] == 5
    assert git["demand_job_count"] == 1
    assert docker["demand_score"] > git["demand_score"]
    assert docker["priority_score"] > git["priority_score"]


def test_stale_practice_is_excluded_and_invalidates_existing_plan(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3", profile_has_docker=True)
    session_id = _completed_session(repository, mode="user_practice", score=40)
    service = LearningPlanService(repository)
    original = service.create_plan(opportunity_id="job_learning")
    assert original["plan"]["source_session_ids"] == [session_id]
    assert original["freshness"]["current"] is True

    opportunity = repository.get_opportunity("job_learning")
    assert opportunity is not None
    opportunity.jd_text += " 新增部署要求。"
    repository.upsert_opportunity(opportunity)

    assert service.freshness(original["plan"]["plan_id"])["state"] == "stale"
    regenerated = service.create_plan(opportunity_id="job_learning")
    assert regenerated["plan"]["source_session_ids"] == []
    assert all(item["canonical_name"] != "Docker" for item in regenerated["gaps"])


def test_codex_proposal_is_draft_and_cas_user_gates_are_enforced(tmp_path: Path) -> None:
    repository = _repository(tmp_path / "career.sqlite3")
    service = LearningPlanService(repository)
    snapshot = service.create_plan(
        opportunity_id="job_learning",
        weekly_minutes=1000,
        duration_days=14,
        created_by="codex",
    )
    plan = snapshot["plan"]
    docker_gap = _gap(snapshot, "Docker")

    proposed = service.submit_codex_task_proposal(
        plan_id=plan["plan_id"],
        gap_id=docker_gap["gap_id"],
        task_type="review",
        title="Codex复盘Docker知识",
        objective="根据已存在缺口生成复盘草稿。",
        steps=["复盘概念", "列出未知项"],
        success_criteria=["用户检查复盘结果"],
        estimated_minutes=30,
        expected_plan_revision=plan["revision"],
    )
    codex_task = next(item for item in proposed["tasks"] if item["created_by"] == "codex")
    assert proposed["plan"]["status"] == "draft"
    assert codex_task["status"] == "draft"

    with pytest.raises(ValueError, match="已变化"):
        service.submit_codex_task_proposal(
            plan_id=plan["plan_id"],
            gap_id=docker_gap["gap_id"],
            task_type="study",
            title="过期提案",
            objective="使用过期版本提交。",
            steps=["一步"],
            success_criteria=["用户检查"],
            estimated_minutes=30,
            expected_plan_revision=plan["revision"],
        )
    with pytest.raises(PermissionError, match="只有用户"):
        service.activate_plan(
            plan["plan_id"],
            expected_revision=proposed["plan"]["revision"],
            actor="codex",
        )
    activated = service.activate_plan(
        plan["plan_id"],
        expected_revision=proposed["plan"]["revision"],
        actor="user",
    )
    active_task = next(item for item in activated["tasks"] if item["task_id"] == codex_task["task_id"])
    assert active_task["status"] == "active"
    with pytest.raises(PermissionError, match="只有用户"):
        service.complete_task(
            active_task["task_id"],
            expected_revision=active_task["revision"],
            actor="codex",
        )
    with pytest.raises(PermissionError, match="只有用户"):
        service.complete_plan(
            plan["plan_id"],
            expected_revision=activated["plan"]["revision"],
            actor="codex",
        )
    persisted = LearningPlanRepository(repository).get_plan(plan["plan_id"])
    assert persisted is not None and persisted.status == "active"


def test_practice_attempt_can_prepare_evidence_but_user_still_completes(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path / "career.sqlite3", profile_has_docker=True)
    _completed_session(repository, mode="user_practice", score=40)
    high_session_id = _completed_session(repository, mode="user_practice", score=95)
    service = LearningPlanService(repository)
    snapshot = service.create_plan(
        opportunity_id="job_learning",
        weekly_minutes=600,
        duration_days=14,
    )
    plan = snapshot["plan"]
    mock_task = next(item for item in snapshot["tasks"] if item["task_type"] == "mock_interview")
    activated = service.activate_plan(
        plan["plan_id"], expected_revision=plan["revision"], actor="user"
    )
    active_task = next(item for item in activated["tasks"] if item["task_id"] == mock_task["task_id"])

    result = service.record_practice_attempt(
        task_id=active_task["task_id"],
        source_session_id=high_session_id,
        expected_task_revision=active_task["revision"],
        created_by="codex",
    )

    assert result["attempt"]["result"] == "evidence_ready"
    assert result["task"]["status"] == "evidence_ready"
    assert result["userConfirmationStillRequired"] is True
    completed = service.complete_task(
        active_task["task_id"],
        expected_revision=result["task"]["revision"],
        actor="user",
    )
    assert completed["status"] == "completed"
