from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import sqlite3
from threading import Barrier

import pytest

from desktop_reply_agent.candidate_contribution_hypotheses import (
    CandidateContributionHypothesisService,
)
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import JobOpportunity, JobRequirement
from desktop_reply_agent.career_store import CareerRepository


def _job(opportunity_id: str, company: str, title: str, jd: str) -> JobOpportunity:
    return JobOpportunity(
        opportunity_id=opportunity_id,
        company_name=company,
        job_title=title,
        jd_text=(jd + "。") * 6,
        role_responsibilities=(jd + "。") * 2,
    )


def _seed(tmp_path, *, claim_use_scopes=None):
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        _job(
            "job_agent",
            "甲公司",
            "企业 Agent 工程师",
            "负责 RAG、多智能体、工作流、工具调用和事实审计",
        )
    )
    repository.upsert_opportunity(
        _job(
            "job_industry",
            "乙公司",
            "工业智能算法工程师",
            "负责工业故障诊断、时序数据、模型评估和现场落地",
        )
    )
    for opportunity_id, requirement_id, name in (
        ("job_agent", "requirement_agent", "RAG 与 Agent"),
        ("job_industry", "requirement_industry", "故障诊断与时序数据"),
    ):
        repository.replace_job_requirements(
            opportunity_id,
            [
                JobRequirement(
                    requirement_id=requirement_id,
                    opportunity_id=opportunity_id,
                    category="skill",
                    canonical_name=name,
                    requirement_text=f"需要{name}能力",
                    importance="required",
                    learnability="medium",
                )
            ],
        )
    evidence_service = CandidateEvidenceService(repository)
    draft = evidence_service.create_draft(
        evidence_id="candidate_evidence_project_shared",
        evidence_type="project",
        title="可追溯智能分析项目",
        objective="让分析结论可复核并在失败时安全降级",
        responsibilities=["本人负责需求拆解、核心流程实现和测试"],
        technical_stack=["Python", "RAG", "时序分析"],
        challenges=["来源冲突和数据漂移"],
        actions=["实现证据引用、回归测试和失败恢复"],
        verifiable_results=["保留测试报告和审计日志"],
        retrospective="需要重新熟悉部分算法细节",
        source_references=[r"local:C:\private\project.md"],
        source_kind="manual",
        claims=[
            {
                "claim_id": "candidate_claim_shared_role",
                "claim_type": "responsibility",
                "statement": "本人负责需求拆解、核心流程实现和回归测试",
                "skills": ["Python", "RAG"],
                "metrics": ["测试报告可复查"],
                "source_reference": r"local:C:\private\project.md",
                "use_scopes": claim_use_scopes
                or ["analysis", "resume", "recruiter_chat", "interview"],
            }
        ],
    )
    return repository, evidence_service, draft


def test_same_fact_master_produces_job_specific_draft_hypotheses(tmp_path) -> None:
    repository, _evidence, _draft = _seed(tmp_path)
    service = CandidateContributionHypothesisService(repository)

    first = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]
    second = service.generate_for_opportunity(
        "job_industry",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]

    assert first["created"] is True
    assert second["created"] is True
    assert first["hypothesis"]["opportunity_id"] == "job_agent"
    assert second["hypothesis"]["opportunity_id"] == "job_industry"
    assert first["hypothesis"]["hypothesis_text"] != second["hypothesis"]["hypothesis_text"]
    assert first["hypothesis"]["source_fingerprint"] == second["hypothesis"]["source_fingerprint"]
    assert first["hypothesis"]["status"] == "draft"
    assert first["hypothesis"]["use_scopes"] == []
    assert first["hypothesis"]["copyPolicy"]["hypothesisIsCandidateFact"] is False

    repeated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]
    assert repeated["created"] is False
    assert repeated["hypothesis"]["hypothesis_id"] == first["hypothesis"]["hypothesis_id"]


def test_unconfirmed_hypothesis_is_learning_only_and_cannot_enter_external_context(
    tmp_path,
) -> None:
    repository, _evidence, _draft = _seed(tmp_path)
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]

    with pytest.raises(ValueError, match="先由本人确认来源"):
        service.confirm(
            generated["hypothesis_id"],
            expected_revision=generated["revision"],
            use_scopes=["recruiter_chat"],
        )

    review = service.mark_needs_review(
        generated["hypothesis_id"],
        expected_revision=generated["revision"],
    )
    assert review["hypothesis"]["status"] == "needs_review"
    assert review["hypothesis"]["use_scopes"] == []
    assert review["learningTasks"]
    assert all(item["status"] == "pending" for item in review["learningTasks"])

    workspace = service.learning_workspace("job_agent")
    assert workspace["hypotheses"][0]["allowedWhileUnconfirmed"] == [
        "learning",
        "memory_prompt",
    ]
    assert service.authorized_snapshot(
        "job_agent", purpose="recruiter_chat"
    )["authorizedHypotheses"] == []

    with pytest.raises(PermissionError):
        service.complete_learning_task(
            review["learningTasks"][0]["task_id"],
            expected_revision=1,
            completion_evidence="AI 自动认为已经掌握",
            actor="codex",
        )
    completed = service.complete_learning_task(
        review["learningTasks"][0]["task_id"],
        expected_revision=1,
        completion_evidence="本人重新打开测试报告并写下方案边界",
    )
    assert completed["status"] == "completed"
    assert completed["completion_evidence"]


def test_user_confirmation_grants_scopes_but_only_bound_claims_are_copy_safe(
    tmp_path,
) -> None:
    repository, evidence, draft = _seed(tmp_path)
    evidence.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]
    confirmed = service.confirm(
        generated["hypothesis_id"],
        expected_revision=generated["revision"],
        use_scopes=["recruiter_chat", "interview"],
    )

    assert confirmed["hypothesis"]["status"] == "confirmed"
    assert confirmed["hypothesis"]["use_scopes"] == [
        "interview",
        "recruiter_chat",
    ]
    assert confirmed["recruiterChatExplanation"] == "允许回复草稿引用；不会因此直接发送"
    assert confirmed["externalWritePerformed"] is False
    assert service.authorized_snapshot(
        "job_agent", purpose="resume"
    )["authorizedHypotheses"] == []

    chat = service.authorized_snapshot("job_agent", purpose="recruiter_chat")
    assert len(chat["authorizedHypotheses"]) == 1
    authorized = chat["authorizedHypotheses"][0]
    assert authorized["positioningGuidanceIsCandidateFact"] is False
    assert authorized["copySafeClaims"] == [
        {
            "claimId": "candidate_claim_shared_role",
            "evidenceId": "candidate_evidence_project_shared",
            "statement": "本人负责需求拆解、核心流程实现和回归测试",
            "claimType": "responsibility",
            "canonicalName": "",
            "skills": ["Python", "RAG"],
            "metrics": ["测试报告可复查"],
        }
    ]
    assert r"C:\private" not in str(chat)
    assert chat["externalWritePerformed"] is False
    actions = [
        item["action"] for item in service.audit(generated["hypothesis_id"])["events"]
    ]
    assert actions == ["generated", "confirmed_with_use_scopes"]


def test_source_change_invalidates_authorized_hypothesis_and_cas_is_enforced(
    tmp_path,
) -> None:
    repository, evidence, draft = _seed(tmp_path)
    confirmed_evidence = evidence.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]
    confirmed = service.confirm(
        generated["hypothesis_id"],
        expected_revision=generated["revision"],
        use_scopes=["resume"],
    )["hypothesis"]
    assert service.authorized_snapshot(
        "job_agent", purpose="resume"
    )["authorizedHypotheses"]

    with pytest.raises(RuntimeError, match="其他操作"):
        service.edit(
            confirmed["hypothesis_id"],
            expected_revision=1,
            hypothesis_text="过期编辑",
            confidence=50,
            follow_up_points=[],
            review_topics=[],
            minimal_verification_tasks=[],
        )

    evidence.update(
        confirmed_evidence["record"]["evidence_id"],
        expected_version=confirmed_evidence["record"]["version"],
        title="可追溯智能分析项目（本人重新核对中）",
    )
    snapshot = service.authorized_snapshot("job_agent", purpose="resume")
    assert snapshot["authorizedHypotheses"] == []
    assert snapshot["staleHypothesisIds"] == [confirmed["hypothesis_id"]]


class _UnknownClaimReasoner:
    def generate_contribution_hypothesis(self, context):
        return {
            "sourceClaimIds": ["fake_claim"],
            "hypothesisText": "伪造本人贡献",
            "confidence": 99,
            "followUpPoints": [],
            "reviewTopics": [],
            "minimalVerificationTasks": [],
        }


def test_reasoner_cannot_reference_unknown_candidate_claims(tmp_path) -> None:
    repository, _evidence, _draft = _seed(tmp_path)
    service = CandidateContributionHypothesisService(
        repository,
        reasoner=_UnknownClaimReasoner(),
    )
    with pytest.raises(ValueError, match="未提供"):
        service.generate_for_opportunity(
            "job_agent",
            source_evidence_ids=["candidate_evidence_project_shared"],
            created_by="codex",
        )


def test_hypothesis_scope_cannot_elevate_bound_atomic_claim_scope(tmp_path) -> None:
    repository, evidence, draft = _seed(
        tmp_path,
        claim_use_scopes=["analysis"],
    )
    evidence.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]

    with pytest.raises(PermissionError, match="cannot elevate"):
        service.confirm(
            generated["hypothesis_id"],
            expected_revision=generated["revision"],
            use_scopes=["recruiter_chat"],
        )
    assert service.authorized_snapshot(
        "job_agent",
        purpose="recruiter_chat",
    )["authorizedHypotheses"] == []


def test_claim_scope_revocation_fails_closed_in_authorized_snapshot(tmp_path) -> None:
    repository, evidence, draft = _seed(tmp_path)
    confirmed_evidence = evidence.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]
    confirmed = service.confirm(
        generated["hypothesis_id"],
        expected_revision=generated["revision"],
        use_scopes=["resume"],
    )["hypothesis"]

    evidence.update(
        confirmed_evidence["record"]["evidence_id"],
        expected_version=confirmed_evidence["record"]["version"],
        claims=[
            {
                "claim_id": "candidate_claim_shared_role",
                "claim_type": "responsibility",
                "statement": "I owned requirement decomposition and regression tests.",
                "skills": ["Python", "RAG"],
                "metrics": ["reviewable test report"],
                "use_scopes": ["analysis"],
            }
        ],
    )
    snapshot = service.authorized_snapshot("job_agent", purpose="resume")
    assert snapshot["authorizedHypotheses"] == []
    assert snapshot["permissionRevokedHypothesisIds"] == [
        confirmed["hypothesis_id"]
    ]


def test_jd_change_stales_old_hypothesis_and_creates_new_identity(tmp_path) -> None:
    repository, evidence, draft = _seed(tmp_path)
    evidence.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    service = CandidateContributionHypothesisService(repository)
    first = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]
    confirmed = service.confirm(
        first["hypothesis_id"],
        expected_revision=first["revision"],
        use_scopes=["resume"],
    )["hypothesis"]

    repository.upsert_opportunity(
        _job(
            "job_agent",
            "Company A",
            "Enterprise Agent Engineer",
            "Now requires tool isolation, evaluation gates, and incident recovery",
        )
    )
    stale = service.authorized_snapshot("job_agent", purpose="resume")
    assert stale["authorizedHypotheses"] == []
    assert stale["staleHypothesisIds"] == [confirmed["hypothesis_id"]]

    regenerated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]
    assert regenerated["created"] is True
    assert regenerated["hypothesis"]["hypothesis_id"] != first["hypothesis_id"]
    assert regenerated["hypothesis"]["trigger_text_hash"] != first["trigger_text_hash"]


def test_draft_replacement_does_not_supersede_until_user_confirms_it(tmp_path) -> None:
    repository, evidence, draft = _seed(tmp_path)
    evidence.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]
    confirmed = service.confirm(
        generated["hypothesis_id"],
        expected_revision=generated["revision"],
        use_scopes=["resume"],
    )["hypothesis"]
    replacement = evidence.create_draft(
        evidence_id="candidate_evidence_project_replacement",
        evidence_type="project",
        title="Replacement evidence awaiting user review",
        objective="Replace the old record only after explicit user confirmation.",
        supersedes_evidence_id="candidate_evidence_project_shared",
        claims=[
            {
                "claim_id": "candidate_claim_replacement_role",
                "claim_type": "responsibility",
                "statement": "I rechecked the project boundary and retained evidence.",
                "use_scopes": ["analysis", "resume"],
            }
        ],
    )

    assert service.authorized_snapshot(
        "job_agent", purpose="resume"
    )["authorizedHypotheses"]
    evidence.confirm(
        replacement["record"]["evidence_id"],
        expected_version=replacement["record"]["version"],
    )
    after_confirmation = service.authorized_snapshot("job_agent", purpose="resume")
    assert after_confirmation["authorizedHypotheses"] == []
    assert after_confirmation["staleHypothesisIds"] == [confirmed["hypothesis_id"]]


def test_hr_trigger_is_hash_only_exact_context_and_rejects_private_paths(
    tmp_path,
) -> None:
    repository, evidence, draft = _seed(tmp_path)
    evidence.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )
    service = CandidateContributionHypothesisService(repository)
    raw_question = "Which project best demonstrates grounded agent evaluation?"
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
        trigger_kind="hr_question",
        trigger_reference="hr_question_1",
        trigger_text=raw_question,
    )[0]["hypothesis"]
    confirmed = service.confirm(
        generated["hypothesis_id"],
        expected_revision=generated["revision"],
        use_scopes=["recruiter_chat"],
    )["hypothesis"]

    assert raw_question not in str(service.audit(confirmed["hypothesis_id"]))
    assert confirmed["trigger_text_hash"] == sha256(raw_question.encode()).hexdigest()
    assert service.authorized_snapshot(
        "job_agent", purpose="recruiter_chat"
    )["contextMismatchHypothesisIds"] == [confirmed["hypothesis_id"]]
    exact = service.authorized_snapshot(
        "job_agent",
        purpose="recruiter_chat",
        trigger_kind="hr_question",
        trigger_reference=confirmed["trigger_reference"],
        trigger_text_hash=confirmed["trigger_text_hash"],
    )
    assert [item["hypothesisId"] for item in exact["authorizedHypotheses"]] == [
        confirmed["hypothesis_id"]
    ]
    mismatch = service.authorized_snapshot(
        "job_agent",
        purpose="recruiter_chat",
        trigger_kind="hr_question",
        trigger_reference=confirmed["trigger_reference"],
        trigger_text_hash="0" * 64,
    )
    assert mismatch["authorizedHypotheses"] == []
    assert mismatch["contextMismatchHypothesisIds"] == [confirmed["hypothesis_id"]]

    with pytest.raises(ValueError, match="private path"):
        service.generate_for_opportunity(
            "job_agent",
            source_evidence_ids=["candidate_evidence_project_shared"],
            trigger_kind="hr_question",
            trigger_reference="hr_question_private",
            trigger_text=r"Read C:\private\interview_notes.txt",
        )
    with pytest.raises(ValueError, match="opaque identifier"):
        service.generate_for_opportunity(
            "job_agent",
            source_evidence_ids=["candidate_evidence_project_shared"],
            trigger_kind="hr_question",
            trigger_reference=r"C:\private\question.txt",
            trigger_text="Safe question text",
        )


def test_repository_denies_preconfirmed_forged_and_fake_claim_records(tmp_path) -> None:
    repository, _evidence, _draft = _seed(tmp_path)
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]
    current = service.repository.get(generated["hypothesis_id"])
    assert current is not None

    preconfirmed = replace(
        current,
        hypothesis_id="candidate_contribution_hypothesis_preconfirmed",
        status="confirmed",
        use_scopes=["analysis"],
        confirmed_by="user",
        confirmed_at=current.updated_at,
    )
    with pytest.raises(PermissionError, match="unconfirmed"):
        service.repository.create(preconfirmed)

    forged_current = replace(current, hypothesis_text="forged current state")
    forged_update = replace(
        forged_current,
        hypothesis_text="forged update",
        revision=forged_current.revision + 1,
    )
    with pytest.raises(RuntimeError, match="forged or became stale"):
        service.repository.transition(
            forged_current,
            forged_update,
            action="edited",
            actor="user",
        )
    with pytest.raises(PermissionError, match="only the user"):
        service.repository.transition(
            current,
            replace(current, hypothesis_text="AI edit", revision=2),
            action="edited",
            actor="codex",
        )

    fake_basis = [dict(item) for item in current.inference_basis]
    candidate_basis = next(
        item for item in fake_basis if item["kind"] == "candidate_claims"
    )
    candidate_basis["referenceIds"] = ["candidate_claim_does_not_exist"]
    fake_claim = replace(
        current,
        hypothesis_id="candidate_contribution_hypothesis_fake_claim",
        source_claim_ids=["candidate_claim_does_not_exist"],
        source_fingerprint="0" * 64,
        inference_basis=fake_basis,
    )
    with pytest.raises(ValueError, match="source claim|来源声明"):
        service.repository.create(fake_claim)


def test_event_ledger_is_append_only_and_draft_cannot_receive_raw_scope(tmp_path) -> None:
    repository, _evidence, _draft = _seed(tmp_path)
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]

    connection = sqlite3.connect(repository.path)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE candidate_contribution_hypothesis_events "
                "SET actor = 'user' WHERE hypothesis_id = ?",
                (generated["hypothesis_id"],),
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM candidate_contribution_hypothesis_events "
                "WHERE hypothesis_id = ?",
                (generated["hypothesis_id"],),
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="confirmed"):
            connection.execute(
                """
                INSERT INTO candidate_contribution_hypothesis_scopes(
                    hypothesis_id, use_scope, granted_by, granted_at
                ) VALUES (?, 'resume', 'user', '2026-08-01T00:00:00+00:00')
                """,
                (generated["hypothesis_id"],),
            )
    finally:
        connection.close()


def test_learning_task_completion_requires_user_and_current_source(tmp_path) -> None:
    repository, evidence, draft = _seed(tmp_path)
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]
    review = service.mark_needs_review(
        generated["hypothesis_id"],
        expected_revision=generated["revision"],
    )
    task = review["learningTasks"][0]

    with pytest.raises(PermissionError, match="only the user"):
        service.repository.complete_task(
            task["task_id"],
            expected_revision=task["revision"],
            completion_evidence="AI says this is done",
            actor="codex",
        )
    evidence.update(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
        title="Source changed after task creation",
    )
    with pytest.raises(RuntimeError, match="source changed"):
        service.complete_learning_task(
            task["task_id"],
            expected_revision=task["revision"],
            completion_evidence="I reviewed the source myself",
        )


def test_rejected_hypothesis_cannot_be_edited_or_resurrected(tmp_path) -> None:
    repository, _evidence, _draft = _seed(tmp_path)
    service = CandidateContributionHypothesisService(repository)
    generated = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]["hypothesis"]
    rejected = service.reject(
        generated["hypothesis_id"],
        expected_revision=generated["revision"],
        reason="Not relevant to this job",
    )
    with pytest.raises(ValueError, match="cannot be edited"):
        service.edit(
            rejected["hypothesis_id"],
            expected_revision=rejected["revision"],
            hypothesis_text="Try to revive this",
            confidence=50,
            follow_up_points=[],
            review_topics=[],
            minimal_verification_tasks=[],
        )


class _CountingReasoner:
    def __init__(self, barrier=None):
        self.calls = 0
        self.barrier = barrier

    def generate_contribution_hypothesis(self, context):
        self.calls += 1
        if self.barrier is not None:
            self.barrier.wait(timeout=10)
        claim_ids = [
            item["claimId"] for item in context["source"]["claims"]
        ]
        return {
            "sourceClaimIds": claim_ids,
            "hypothesisText": "Draft positioning guidance, not a candidate fact.",
            "confidence": 70,
            "followUpPoints": [],
            "reviewTopics": [],
            "minimalVerificationTasks": [],
        }


def test_sequential_generation_uses_cache_before_calling_reasoner(tmp_path) -> None:
    repository, _evidence, _draft = _seed(tmp_path)
    reasoner = _CountingReasoner()
    service = CandidateContributionHypothesisService(repository, reasoner=reasoner)
    first = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]
    second = service.generate_for_opportunity(
        "job_agent",
        source_evidence_ids=["candidate_evidence_project_shared"],
    )[0]
    assert first["created"] is True
    assert second["created"] is False
    assert reasoner.calls == 1


def test_concurrent_generation_creates_one_hypothesis_row(tmp_path) -> None:
    repository, _evidence, _draft = _seed(tmp_path)
    reasoner = _CountingReasoner(Barrier(2))
    service = CandidateContributionHypothesisService(repository, reasoner=reasoner)

    def generate():
        return service.generate_for_opportunity(
            "job_agent",
            source_evidence_ids=["candidate_evidence_project_shared"],
        )[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: generate(), range(2)))
    assert sorted(item["created"] for item in results) == [False, True]
    assert len(
        service.repository.list(profile_id="primary", opportunity_id="job_agent")
    ) == 1
