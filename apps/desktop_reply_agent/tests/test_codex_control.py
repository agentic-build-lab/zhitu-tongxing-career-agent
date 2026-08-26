from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    CandidateProfile,
    JobOpportunity,
    JobRequirement,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.career_workflow import CareerWorkflowService
from desktop_reply_agent.codex_control import CodexControlService
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.job_requirement_ledger import JobRequirementLedgerService


def _service(tmp_path) -> tuple[CareerRepository, CodexControlService]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            education="本科",
            major="自动化",
            target_roles=["自动化工程师"],
            preferred_cities=["北京"],
            skills=["Python", "PLC"],
            projects="工业控制项目",
            career_goal="从事自动化与智能制造研发",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            opportunity_id="job_a",
            company_name="未来工业",
            job_title="自动化工程师",
            city="北京",
            jd_text=(
                "负责PLC控制系统设计、Python数据分析、现场设备联调与控制策略优化，"
                "参与需求评审、测试验证、故障定位和技术文档建设。要求具备自动控制基础、"
                "良好的工程沟通能力，并能用可复现项目说明实际解决问题的过程与结果。"
            ),
        )
    )
    return repository, CodexControlService(repository)


def _confirm_control_test_evidence(repository: CareerRepository) -> None:
    skills = ["Python", "PLC", "自动控制"]
    service = CandidateEvidenceService(repository)
    draft = service.create_draft(
        evidence_type="project",
        title="Synthetic industrial-control fixture project",
        objective="Exercise authoritative analysis mirroring with confirmed facts.",
        technical_stack=skills,
        claims=[
            {
                "claim_type": "skill",
                "statement": f"Synthetic fixture confirms use of {skill}.",
                "canonical_name": skill,
                "skills": [skill],
                "source_reference": "fixture:test_codex_control",
                "use_scopes": ["analysis"],
            }
            for skill in skills
        ],
        source_references=["fixture:test_codex_control"],
        source_kind="manual",
    )
    service.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )


def _complete_job_for_gate_test(repository: CareerRepository) -> None:
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.salary_text = "20-30K"
    opportunity.company_stage = "成长型企业"
    opportunity.industry_outlook = "智能制造与AI应用持续增长"
    opportunity.work_schedule = "双休"
    opportunity.interview_format = "线上两轮"
    opportunity.written_test = "无笔试"
    opportunity.interview_difficulty = "中等"
    repository.upsert_opportunity(opportunity)


def test_codex_claim_returns_bounded_context_and_audit(tmp_path) -> None:
    repository, service = _service(tmp_path)
    created = service.enqueue(
        work_type="job_analysis",
        opportunity_id="job_a",
        priority=80,
        input_payload={"dedupeKey": "analysis:job_a"},
    )

    claimed = service.claim_next(actor="codex", lease_minutes=15)

    assert claimed is not None
    assert claimed["workItem"]["work_item_id"] == created["workItem"]["work_item_id"]
    assert claimed["context"]["opportunity"]["company_name"] == "未来工业"
    assert claimed["context"]["candidateProfile"]["major"] == "自动化"
    events = repository.list_codex_audit_events(
        work_item_id=claimed["workItem"]["work_item_id"]
    )
    assert {event.event_type for event in events} == {"work_enqueued", "work_claimed"}


def test_codex_application_artifact_is_visible_as_local_draft(tmp_path) -> None:
    repository, service = _service(tmp_path)
    created = service.enqueue(
        work_type="application_draft",
        opportunity_id="job_a",
    )
    claimed = service.claim_next(actor="codex")
    assert claimed is not None

    artifact = service.submit_artifact(
        created["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        artifact_type="application_draft",
        content_payload={
            "resumeMarkdown": "# 候选人\n\n自动化与Python项目经验",
            "messageDraft": "您好，我想进一步了解该岗位的控制系统方向。",
        },
    )
    completed = service.complete(
        created["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        result_payload={"artifactId": artifact["artifact"]["artifact_id"]},
    )

    assert artifact["mirroredApplicationDraftId"].startswith("application_codex_")
    assert repository.list_application_drafts("job_a")[0].message_draft.startswith("您好")
    assert completed["status"] == "completed"
    assert service.status()["liveExternalWritesEnabled"] is False
    assert service.status()["callerCanPerformExternalWrites"] is False
    assert service.status()["externalWriteCapabilityScope"] == "caller"


def test_codex_job_analysis_artifact_updates_authoritative_assessment(tmp_path) -> None:
    repository, service = _service(tmp_path)
    _confirm_control_test_evidence(repository)
    created = service.enqueue(work_type="job_analysis", opportunity_id="job_a")
    claimed = service.claim_next(actor="codex")
    assert claimed is not None

    artifact = service.submit_artifact(
        created["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        artifact_type="job_analysis",
        content_payload={
            "evidenceIds": ["jd:job_a"],
            "assessment": {
                "total_score": 81,
                "fit_score": 88,
                "salary_score": 70,
                "company_score": 72,
                "competition_score": 79,
                "long_term_score": 86,
                "recommendation": "建议优先准备",
                "explanation": "自动化与Python项目可形成直接证据。",
            },
        },
    )

    stored = repository.get_assessment("job_a")
    assert stored is not None
    assert stored.total_score == 80
    assert stored.opportunity_id == "job_a"
    assert artifact["mirroredAssessmentOpportunityId"] == "job_a"
    assert artifact["artifact"]["content_payload"]["assessment"]["total_score"] == 80


def test_job_analysis_total_is_recomputed_with_manual_priority(tmp_path) -> None:
    repository, service = _service(tmp_path)
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.priority_manual = 100
    repository.upsert_opportunity(opportunity)
    created = service.enqueue(work_type="job_analysis", opportunity_id="job_a")
    claimed = service.claim_next(actor="codex")
    assert claimed is not None

    artifact = service.submit_artifact(
        created["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        artifact_type="job_analysis",
        content_payload={
            "evidenceIds": ["jd:job_a"],
            "assessment": {
                "total_score": 999,
                "fit_score": 50,
                "salary_score": 50,
                "company_score": 50,
                "competition_score": 50,
                "long_term_score": 50,
            },
        },
    )

    stored = repository.get_assessment("job_a")
    assert stored is not None
    assert stored.weighted_score == 60
    assert stored.total_score == max(
        0,
        stored.weighted_score - stored.gate_penalty,
    )
    assert (
        artifact["artifact"]["content_payload"]["assessment"]["total_score"]
        == stored.total_score
    )


@pytest.mark.parametrize(
    (
        "component_scores",
        "malicious_component",
        "expected_gate_state",
        "expected_component_status",
    ),
    [
        (
            {
                "fit_score": 20,
                "salary_score": 85,
                "company_score": 85,
                "competition_score": 85,
                "long_term_score": 85,
            },
            "fit",
            "excluded",
            "excluded",
        ),
        (
            {
                "fit_score": 85,
                "salary_score": 85,
                "company_score": 40,
                "competition_score": 85,
                "long_term_score": 85,
            },
            "company",
            "review",
            "review",
        ),
    ],
)
def test_codex_job_analysis_cannot_override_server_component_gates(
    tmp_path,
    component_scores,
    malicious_component,
    expected_gate_state,
    expected_component_status,
) -> None:
    repository, service = _service(tmp_path)
    _complete_job_for_gate_test(repository)
    created = service.enqueue(work_type="job_analysis", opportunity_id="job_a")
    claimed = service.claim_next(actor="codex")
    assert claimed is not None

    artifact = service.submit_artifact(
        created["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        artifact_type="job_analysis",
        content_payload={
            "evidenceIds": ["jd:job_a"],
            "assessment": {
                "total_score": 100,
                **component_scores,
                "gate_state": "pass",
                "gate_penalty": 0,
                "gate_failures": [],
                "exclusion_reasons": [],
                "scorecard": {
                    malicious_component: {
                        "label": malicious_component,
                        "score": component_scores[f"{malicious_component}_score"],
                        "weight": 100,
                        "minimum": 0,
                        "critical": 0,
                        "status": "pass",
                        "factors": ["caller supplied"],
                    }
                },
            },
        },
    )

    stored = repository.get_assessment("job_a")
    assert stored is not None
    settings = repository.load_scoring_settings()
    expected_minimum = getattr(
        settings,
        f"{malicious_component}_minimum_score",
    )
    assert stored.gate_state == expected_gate_state
    assert stored.scorecard[malicious_component]["status"] == expected_component_status
    assert stored.scorecard[malicious_component]["minimum"] == expected_minimum
    assert stored.gate_penalty > 0
    assert stored.weighted_score is not None
    assert stored.total_score == max(
        0,
        stored.weighted_score - stored.gate_penalty,
    )
    mirrored = artifact["artifact"]["content_payload"]["assessment"]
    assert mirrored["gate_state"] == stored.gate_state
    assert mirrored["gate_penalty"] == stored.gate_penalty
    assert mirrored["weighted_score"] == stored.weighted_score
    assert mirrored["total_score"] == stored.total_score


def test_workflow_bound_artifact_rejects_stale_state(tmp_path) -> None:
    repository, service = _service(tmp_path)
    created = service.enqueue(
        work_type="job_analysis",
        opportunity_id="job_a",
        input_payload={"stateFingerprint": "outdated"},
    )
    claimed = service.claim_next(actor="codex")
    assert claimed is not None

    with pytest.raises(ValueError, match="结果已过期"):
        service.submit_artifact(
            created["workItem"]["work_item_id"],
            actor="codex",
            claim_token=claimed["claimToken"],
            artifact_type="job_analysis",
            content_payload={
                "evidenceIds": ["jd:job_a"],
                "assessment": {
                    "total_score": 60,
                    "fit_score": 60,
                    "salary_score": 60,
                    "company_score": 60,
                    "competition_score": 60,
                    "long_term_score": 60,
                },
            },
        )


def _claimed_workflow_research(
    repository: CareerRepository,
    service: CodexControlService,
) -> tuple[dict, dict]:
    JobRequirementLedgerService(repository).sync_opportunity("job_a")
    seeded = CareerWorkflowService(repository).seed_next("job_a")
    assert seeded["created"] is True
    assert seeded["plan"]["nextWorkType"] == "company_research"
    claimed = service.claim_next(actor="codex")
    assert claimed is not None
    return seeded, claimed


def _record_workflow_research(repository: CareerRepository) -> str:
    result = CompanyResearchService(repository).record(
        opportunity_id="job_a",
        category="company_stage",
        source_url="https://example.com/company/stage",
        source_title="企业公开资料",
        summary="企业当前业务阶段已由公开资料核实。",
        confidence=80,
        claim_type="verified_fact",
        source_type="company_official",
        source_tier="primary",
    )
    return str(result["evidence"]["evidence_id"])


def _submit_bound_job_analysis(
    repository: CareerRepository,
    service: CodexControlService,
) -> tuple[dict, dict]:
    workflow = CareerWorkflowService(repository)
    created = service.enqueue(
        work_type="job_analysis",
        opportunity_id="job_a",
        input_payload={
            "stateFingerprint": workflow.plan("job_a")["stateFingerprint"],
            **workflow.binding_fingerprints("job_a"),
        },
    )
    claimed = service.claim_next(actor="codex")
    assert claimed is not None
    service.submit_artifact(
        created["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        artifact_type="job_analysis",
        content_payload={
            "evidenceIds": ["jd:job_a"],
            "assessment": {
                "fit_score": 80,
                "salary_score": 70,
                "company_score": 75,
                "competition_score": 65,
                "long_term_score": 85,
            },
        },
    )
    return created, claimed


def test_company_research_artifact_accepts_evidence_recorded_during_work(
    tmp_path,
) -> None:
    repository, service = _service(tmp_path)
    seeded, claimed = _claimed_workflow_research(repository, service)
    evidence_id = _record_workflow_research(repository)

    artifact = service.submit_artifact(
        seeded["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        artifact_type="company_research",
        content_payload={
            "evidenceIds": [evidence_id],
            "summary": "已完成有来源的企业阶段研究。",
        },
    )

    assert artifact["artifact"]["artifact_type"] == "company_research"
    assert artifact["liveExternalWritesEnabled"] is False
    completed = service.complete(
        seeded["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
    )
    assert completed["status"] == "completed"


def test_current_bound_artifact_can_complete(tmp_path) -> None:
    repository, service = _service(tmp_path)
    created, claimed = _submit_bound_job_analysis(repository, service)

    completed = service.complete(
        created["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
    )

    assert completed["status"] == "completed"


@pytest.mark.parametrize(
    "changed_binding",
    ["profile", "jd", "requirements", "evidence", "scoring", "stage"],
)
def test_complete_rejects_artifact_when_bound_context_changes(
    tmp_path,
    changed_binding: str,
) -> None:
    repository, service = _service(tmp_path)
    if changed_binding == "evidence":
        opportunity = repository.get_opportunity("job_a")
        assert opportunity is not None
        opportunity.status = ApplicationStatus.RESEARCHING
        repository.upsert_opportunity(opportunity)
    created, claimed = _submit_bound_job_analysis(repository, service)

    if changed_binding == "profile":
        profile = repository.load_profile()
        profile.skills.append("ROS2")
        repository.save_profile(profile)
    elif changed_binding == "jd":
        opportunity = repository.get_opportunity("job_a")
        assert opportunity is not None
        opportunity.jd_text += " 新增要求：负责机器人安全控制。"
        repository.upsert_opportunity(opportunity)
    elif changed_binding == "requirements":
        repository.replace_job_requirements(
            "job_a",
            [
                *repository.list_job_requirements("job_a"),
                JobRequirement(
                    requirement_id="requirement_added_after_artifact",
                    opportunity_id="job_a",
                    category="skill",
                    canonical_name="ROS2",
                    requirement_text="熟悉ROS2",
                ),
            ],
        )
    elif changed_binding == "evidence":
        CompanyResearchService(repository).record(
            opportunity_id="job_a",
            category="risk",
            source_url="https://example.com/company/new-risk",
            source_title="新增风险资料",
            summary="新增一项需要重新纳入岗位判断的风险证据。",
            confidence=80,
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    elif changed_binding == "scoring":
        settings = repository.load_scoring_settings()
        settings.fit_weight -= 1
        settings.salary_weight += 1
        repository.save_scoring_settings(settings)
    else:
        opportunity = repository.get_opportunity("job_a")
        assert opportunity is not None
        opportunity.status = ApplicationStatus.READY
        repository.upsert_opportunity(opportunity)

    with pytest.raises(ValueError, match="已变化"):
        service.complete(
            created["workItem"]["work_item_id"],
            actor="codex",
            claim_token=claimed["claimToken"],
        )


@pytest.mark.parametrize("changed_fact", ["jd", "profile"])
def test_company_research_artifact_rejects_changed_jd_or_profile(
    tmp_path,
    changed_fact: str,
) -> None:
    repository, service = _service(tmp_path)
    seeded, claimed = _claimed_workflow_research(repository, service)
    evidence_id = _record_workflow_research(repository)
    if changed_fact == "jd":
        opportunity = repository.get_opportunity("job_a")
        assert opportunity is not None
        opportunity.jd_text += " 新增要求：需要机器人系统安全评测经验。"
        repository.upsert_opportunity(opportunity)
    else:
        profile = repository.load_profile()
        profile.skills.append("机器人系统安全")
        repository.save_profile(profile)

    with pytest.raises(ValueError, match="结果已过期"):
        service.submit_artifact(
            seeded["workItem"]["work_item_id"],
            actor="codex",
            claim_token=claimed["claimToken"],
            artifact_type="company_research",
            content_payload={
                "evidenceIds": [evidence_id],
                "summary": "不会写入过期研究产物。",
            },
        )


def test_company_research_artifact_rejects_transition_into_applied_stage(
    tmp_path,
) -> None:
    repository, service = _service(tmp_path)
    seeded, claimed = _claimed_workflow_research(repository, service)
    evidence_id = _record_workflow_research(repository)
    opportunity = repository.get_opportunity("job_a")
    assert opportunity is not None
    opportunity.status = "applied"
    repository.upsert_opportunity(opportunity)

    with pytest.raises(ValueError, match="流程阶段已变化"):
        service.submit_artifact(
            seeded["workItem"]["work_item_id"],
            actor="codex",
            claim_token=claimed["claimToken"],
            artifact_type="company_research",
            content_payload={
                "evidenceIds": [evidence_id],
                "summary": "岗位已进入投递阶段，不应写入旧研究任务产物。",
            },
        )


def test_artifact_type_and_evidence_scope_must_match_claimed_work(tmp_path) -> None:
    _, service = _service(tmp_path)
    created = service.enqueue(work_type="job_analysis", opportunity_id="job_a")
    claimed = service.claim_next(actor="codex")
    assert claimed is not None

    with pytest.raises(ValueError, match="产物类型"):
        service.submit_artifact(
            created["workItem"]["work_item_id"],
            actor="codex",
            claim_token=claimed["claimToken"],
            artifact_type="hr_reply_draft",
            content_payload={"messageDraft": "不会保存"},
        )
    with pytest.raises(ValueError, match="不存在、跨岗位或已失效"):
        service.submit_artifact(
            created["workItem"]["work_item_id"],
            actor="codex",
            claim_token=claimed["claimToken"],
            artifact_type="job_analysis",
            content_payload={
                "evidenceIds": ["evidence:other_job"],
                "assessment": {
                    "total_score": 60,
                    "fit_score": 60,
                    "salary_score": 60,
                    "company_score": 60,
                    "competition_score": 60,
                    "long_term_score": 60,
                },
            },
        )


def test_codex_work_deduplicates_open_items(tmp_path) -> None:
    _, service = _service(tmp_path)

    first = service.enqueue(
        work_type="company_research",
        opportunity_id="job_a",
        input_payload={"dedupeKey": "company:未来工业"},
    )
    second = service.enqueue(
        work_type="company_research",
        opportunity_id="job_a",
        input_payload={"dedupeKey": "company:未来工业"},
    )

    assert first["created"] is True
    assert second["created"] is False
    assert second["workItem"]["work_item_id"] == first["workItem"]["work_item_id"]


def test_codex_work_deduplication_is_atomic_under_concurrency(tmp_path) -> None:
    repository, _ = _service(tmp_path)

    def enqueue_once(_: int) -> dict[str, object]:
        service = CodexControlService(CareerRepository(repository.path))
        return service.enqueue(
            work_type="company_research",
            opportunity_id="job_a",
            input_payload={"dedupeKey": "company:未来工业"},
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(enqueue_once, range(16)))

    assert sum(bool(item["created"]) for item in results) == 1
    work_item_ids = {
        str(item["workItem"]["work_item_id"])  # type: ignore[index]
        for item in results
    }
    assert len(work_item_ids) == 1
    active = repository.list_codex_work_items(status="pending", limit=100)
    assert len(active) == 1


def test_codex_cannot_complete_another_actor_work(tmp_path) -> None:
    _, service = _service(tmp_path)
    created = service.enqueue(work_type="hr_reply_draft", conversation_key="hr:1")
    claimed = service.claim_next(actor="codex")
    assert claimed is not None

    try:
        service.complete(
            created["workItem"]["work_item_id"],
            actor="deepseek",
            claim_token=claimed["claimToken"],
        )
    except ValueError as exc:
        assert "令牌无效" in str(exc)
    else:
        raise AssertionError("不同模型不应覆盖Codex已领取的工作项")


def test_user_can_cancel_pending_codex_work(tmp_path) -> None:
    _, service = _service(tmp_path)
    created = service.enqueue(work_type="company_research", opportunity_id="job_a")

    cancelled = service.cancel(
        created["workItem"]["work_item_id"],
        actor="user",
        reason="改为跨公司样本研究",
    )

    assert cancelled["status"] == "cancelled"
    assert cancelled["result_payload"]["reason"] == "改为跨公司样本研究"


def test_old_claim_token_cannot_overwrite_a_reclaimed_task(tmp_path) -> None:
    repository, service = _service(tmp_path)
    created = service.enqueue(work_type="job_analysis", opportunity_id="job_a")
    first = service.claim_next(actor="codex")
    assert first is not None
    with repository._connection() as connection:
        connection.execute(
            "UPDATE codex_work_items SET lease_expires_at = ? WHERE work_item_id = ?",
            ("2000-01-01T00:00:00+00:00", created["workItem"]["work_item_id"]),
        )

    second = service.claim_next(actor="codex")
    assert second is not None
    assert second["claimToken"] != first["claimToken"]

    with pytest.raises(ValueError, match="令牌无效"):
        service.complete(
            created["workItem"]["work_item_id"],
            actor="codex",
            claim_token=first["claimToken"],
        )
    service.submit_artifact(
        created["workItem"]["work_item_id"],
        actor="codex",
        claim_token=second["claimToken"],
        artifact_type="job_analysis",
        content_payload={
            "evidenceIds": ["jd:job_a"],
            "assessment": {
                "total_score": 75,
                "fit_score": 80,
                "salary_score": 65,
                "company_score": 70,
                "competition_score": 75,
                "long_term_score": 82,
            },
        },
    )
    completed = service.complete(
        created["workItem"]["work_item_id"],
        actor="codex",
        claim_token=second["claimToken"],
    )
    assert completed["status"] == "completed"


def test_work_cannot_complete_before_required_domain_output(tmp_path) -> None:
    _, service = _service(tmp_path)
    created = service.enqueue(work_type="job_analysis", opportunity_id="job_a")
    claimed = service.claim_next(actor="codex")
    assert claimed is not None

    with pytest.raises(ValueError, match="结构化产物"):
        service.complete(
            created["workItem"]["work_item_id"],
            actor="codex",
            claim_token=claimed["claimToken"],
        )


def test_claim_can_be_renewed_and_token_hash_is_never_exposed(tmp_path) -> None:
    _, service = _service(tmp_path)
    service.enqueue(work_type="skill_gap_analysis", opportunity_id="job_a")
    claimed = service.claim_next(actor="codex", lease_minutes=1)
    assert claimed is not None

    renewed = service.renew_claim(
        claimed["workItem"]["work_item_id"],
        actor="codex",
        claim_token=claimed["claimToken"],
        lease_minutes=30,
    )

    assert renewed["lease_expires_at"] > datetime.now(timezone.utc).isoformat()
    assert "claim_token_hash" not in renewed
    assert "claim_token_hash" not in service.get(renewed["work_item_id"])["workItem"]


def test_exhausted_claim_moves_to_dead_letter(tmp_path) -> None:
    repository, service = _service(tmp_path)
    created = service.enqueue(
        work_type="job_analysis",
        opportunity_id="job_a",
        input_payload={"maxAttempts": 1},
    )
    claimed = service.claim_next(actor="codex")
    assert claimed is not None
    with repository._connection() as connection:
        connection.execute(
            "UPDATE codex_work_items SET lease_expires_at = ? WHERE work_item_id = ?",
            ("2000-01-01T00:00:00+00:00", created["workItem"]["work_item_id"]),
        )

    assert service.claim_next(actor="codex") is None
    stored = service.get(created["workItem"]["work_item_id"])["workItem"]
    assert stored["status"] == "dead_letter"
