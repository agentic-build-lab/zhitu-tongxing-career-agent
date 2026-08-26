from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace

from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
)

from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.boss_job_adapter import BossVerificationRequired
import desktop_reply_agent.candidate_automation_orchestrator as orchestrator_module
from desktop_reply_agent.candidate_automation_orchestrator import (
    CandidateAutomationConfig,
    CandidateAutomationOrchestrator,
)


def test_application_cooldown_only_follows_an_external_write_attempt(
    tmp_path,
) -> None:
    configured = 15 * 60

    assert CandidateAutomationOrchestrator._application_cooldown_after_claim(
        {"status": "skipped", "stage": "evaluate"},
        configured_seconds=configured,
    ) == 0
    assert CandidateAutomationOrchestrator._application_cooldown_after_claim(
        {"status": "manual_review", "stage": "request_ready"},
        configured_seconds=configured,
    ) == 0
    assert CandidateAutomationOrchestrator._application_cooldown_after_claim(
        {"status": "manual_review", "stage": "external_execution"},
        configured_seconds=configured,
    ) == configured
    assert CandidateAutomationOrchestrator._application_cooldown_after_claim(
        {"status": "completed", "stage": "initial_outreach_request_ready"},
        configured_seconds=configured,
    ) == configured

    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.record_subsystem_success(
        "boss_application_execution",
        next_attempt_after_seconds=0,
    )
    assert store.subsystem_schedule(
        "boss_application_execution",
        minimum_interval_seconds=0,
    )["due"] is True

    store.record_subsystem_success(
        "boss_application_execution",
        next_attempt_after_seconds=configured,
    )
    schedule = store.subsystem_schedule(
        "boss_application_execution",
        minimum_interval_seconds=0,
    )
    assert schedule["due"] is False
    assert schedule["nextAttemptAt"]
from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.career_models import (
    ApplicationStatus,
    CandidateProfile,
    JobOpportunity,
)
from desktop_reply_agent.platform_application_preview import (
    PlatformApplicationPreviewService,
)


def test_application_resume_path_uses_profile_resume_for_boss_and_local_file_for_zhilian(
    tmp_path,
) -> None:
    resume_path = tmp_path / "简历（测试公司-AI工程师）.pdf"
    resume_path.write_bytes(b"synthetic resume")
    repository = CareerRepository(tmp_path / "career.sqlite3")
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3"),
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=False,
            resume_path=str(resume_path),
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    assert orchestrator._application_resume_path(
        "https://www.zhipin.com/job_detail/abc123.html"
    ) is None
    assert orchestrator._application_resume_path(
        "https://www.zhaopin.com/jobdetail/job_100001.htm"
    ) == resume_path


def _enable_external_writes(
    platform: PlatformApplicationPreviewService,
) -> None:
    platform.approval_store.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )


def _enabled_boss_access(store: CandidateAutomationStore) -> BossPlatformAccessController:
    settings = store.load_settings()
    settings["bossActiveBrowserAutomationEnabled"] = True
    store.save_settings(settings)
    controller = BossPlatformAccessController(store)
    controller.mark_owner_verified(
        confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
        note="synthetic test owner verification",
    )
    controller.reopen_system_gate(
        confirmation=BOSS_REOPEN_CONFIRMATION,
        note="synthetic test system reopen",
    )
    return controller


def _confirm_test_skill_evidence(
    repository: CareerRepository,
    *,
    title: str,
    skills: list[str],
) -> None:
    """Seed explicit user-confirmed evidence for automation-path fixtures."""
    service = CandidateEvidenceService(repository)
    draft = service.create_draft(
        evidence_type="project",
        title=title,
        objective="Exercise the orchestrator with confirmed synthetic test evidence.",
        technical_stack=skills,
        claims=[
            {
                "claim_id": f"test_skill_{index}",
                "claim_type": "skill",
                "statement": f"Synthetic fixture confirms use of {skill}.",
                "canonical_name": skill,
                "skills": [skill],
                "source_reference": "fixture:test_candidate_automation_orchestrator",
                "use_scopes": ["analysis"],
            }
            for index, skill in enumerate(skills, start=1)
        ],
        source_references=["fixture:test_candidate_automation_orchestrator"],
        source_kind="manual",
    )
    service.confirm(
        draft["record"]["evidence_id"],
        expected_version=draft["record"]["version"],
    )


def test_orchestrator_is_inert_until_runtime_is_enabled_and_resumed(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=True,
            execution_mode="full_automatic",
        ),
        executor=lambda _request, _result: (_ for _ in ()).throw(
            AssertionError("暂停状态不能调用外部执行器")
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )
    result = orchestrator.run_tick()

    assert result["status"] == "paused"
    assert store.list_work_items() == []


def test_master_switch_prioritizes_today_active_recruiter(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    observed_at = datetime.now(timezone.utc).isoformat()
    repository.upsert_opportunity(
        JobOpportunity(
            "job_unknown_activity",
            company_name="未知活跃公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/unknown.html",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_today_activity",
            company_name="今日活跃公司",
            job_title="大模型应用工程师",
            source_url="https://www.zhipin.com/job_detail/today.html",
            recruiter_activity_text="今日活跃",
            recruiter_activity_observed_at=observed_at,
            recruiter_activity_source="test_snapshot",
        )
    )
    platform = PlatformApplicationPreviewService(repository)
    _enable_external_writes(platform)
    platform.approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["*"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=10,
        max_hr_messages=10,
    )
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=platform,
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=False,
            master_external_automation_enabled=True,
            maximum_enqueue_per_tick=1,
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )
    orchestrator._current_assessment = lambda _opportunity_id: SimpleNamespace(  # type: ignore[method-assign]
        total_score=70
    )

    result = orchestrator.enqueue_eligible_opportunities()

    assert result["created"] == 1
    assert store.list_work_items()[0]["opportunity_id"] == "job_today_activity"


def test_exact_campaign_suppresses_master_wildcard_creation(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    platform = PlatformApplicationPreviewService(repository)
    _enable_external_writes(platform)
    exact = platform.approval_store.create_automation_campaign(
        plugin_name="boss_jobs_candidate",
        allowed_domain="zhipin.com",
        job_title_terms=["AI智能体开发与应用"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=12)
        ).isoformat(),
        max_applications=1,
        max_hr_messages=0,
    )
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3"),
        platform_service=platform,
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=False,
            master_external_automation_enabled=True,
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    result = orchestrator._ensure_master_automation_campaign()
    active = platform.list_automation_campaigns(include_inactive=False)

    assert result == {
        "status": "bounded_active",
        "campaignIds": [exact["campaignId"]],
    }
    assert len(active) == 1
    assert active[0]["jobTitleTerms"] == ["ai智能体开发与应用"]


def test_exact_campaign_target_bypasses_broad_discovery_schedule(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    boss_access = _enabled_boss_access(store)

    class _BroadDiscoveryMustNotRun:
        def execute_next(self, **_kwargs):  # type: ignore[no-untyped-def]
            raise AssertionError("exact target must not fall back to broad search")

    class _ExactTarget:
        calls = 0

        @staticmethod
        def has_matching_target() -> bool:
            return True

        def execute_next(self, *, headless: bool):  # type: ignore[no-untyped-def]
            self.calls += 1
            return SimpleNamespace(
                to_dict=lambda: {
                    "status": "verified",
                    "campaign_id": "campaign_exact",
                    "opportunity_id": "job_exact",
                    "listing_status": "active_public",
                    "updated": 1,
                }
            )

    exact = _ExactTarget()
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=True,
            inbox_sync_enabled=False,
            execution_enabled=False,
        ),
        discovery_service=_BroadDiscoveryMustNotRun(),  # type: ignore[arg-type]
        targeted_verification_service=exact,  # type: ignore[arg-type]
        boss_access_controller=boss_access,
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    result = orchestrator.run_tick()

    assert result["discovery"]["mode"] == "campaign_exact_target"
    assert result["discovery"]["status"] == "verified"
    assert exact.calls == 1


def test_failed_exact_target_defers_unrelated_research_and_execution(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    research_calls: list[str] = []

    class _FailingExactTarget:
        @staticmethod
        def has_matching_target() -> bool:
            return True

        @staticmethod
        def execute_next(*, headless: bool):  # type: ignore[no-untyped-def]
            raise RuntimeError("exact page binding failed")

    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=True,
            inbox_sync_enabled=False,
            execution_enabled=True,
            execution_mode="full_automatic",
        ),
        discovery_service=SimpleNamespace(),  # type: ignore[arg-type]
        targeted_verification_service=_FailingExactTarget(),  # type: ignore[arg-type]
        boss_access_controller=_enabled_boss_access(store),
        research_execution=lambda: research_calls.append("called") or {"status": "complete"},
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    result = orchestrator.run_tick()

    assert result["discovery"]["status"] == "failed"
    assert result["research"]["status"] == "deferred"
    assert result["enqueue"] == {"scanned": 0, "eligible": 0, "created": 0}
    assert result["work"] is None
    assert research_calls == []


def test_execute_override_cannot_claim_work_while_global_interlock_is_closed(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    store.enqueue(
        opportunity_id="job_missing",
        campaign_id="legacy_campaign",
        dedupe_key="a" * 64,
        priority=100,
    )
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=True,
            execution_mode="full_automatic",
        ),
        executor=lambda _request, _result: (_ for _ in ()).throw(
            AssertionError("全局硬锁关闭时不得启动外部执行器")
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    result = orchestrator.run_tick()

    assert result["externalWriteInterlock"][
        "globalExternalWritesEnabled"
    ] is False
    assert result["work"] is None
    assert store.list_work_items()[0]["status"] == "pending"


def test_semi_automatic_mode_never_claims_external_work(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    store.enqueue(
        opportunity_id="job_waiting_for_review",
        campaign_id="campaign_review",
        dedupe_key="b" * 64,
        priority=100,
    )
    platform = PlatformApplicationPreviewService(repository)
    _enable_external_writes(platform)
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=platform,
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=True,
            execution_mode="semi_automatic",
        ),
        executor=lambda _request, _result: (_ for _ in ()).throw(
            AssertionError("半自动模式不得启动外部执行器")
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    result = orchestrator.run_tick()

    assert result["work"] is None
    assert store.list_work_items()[0]["status"] == "pending"


def test_semi_automatic_mode_executes_only_a_user_ready_reply_not_applications(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_manual_reply",
            company_name="人工发送公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/manual-reply.html",
        )
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-07T01:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "manual_reply_conversation",
                    "recruiterName": "招聘者",
                    "companyName": "人工发送公司",
                    "jobTitle": "AI工程师",
                    "unreadCount": 1,
                    "lastMessage": {
                        "direction": "recruiter",
                        "text": "方便聊一下吗",
                        "externalMessageId": "manual_reply_message",
                        "timeText": "2026-08-07T01:00:00+00:00",
                    },
                }
            ],
        }
    )
    reply_id = str(store.list_reply_queue()[0]["reply_id"])
    store.update_reply(
        reply_id,
        status="ready_for_automation",
        risk_level="low",
        reason="用户逐条点击发送",
        reply_text="您好，可以的。",
        opportunity_id="job_manual_reply",
    )
    store.enqueue(
        opportunity_id="job_application_must_wait",
        campaign_id="campaign_manual_mode",
        dedupe_key="c" * 64,
        priority=100,
    )
    platform = PlatformApplicationPreviewService(repository)
    _enable_external_writes(platform)
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=platform,
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=True,
            hr_reply_execution_enabled=True,
            execution_mode="semi_automatic",
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )
    executed: list[str] = []

    def execute_user_reply(item, token):
        executed.append(str(item["reply_id"]))
        return store.finish_reply_claim(
            str(item["reply_id"]),
            token,
            status="manual_review",
            reason="test stopped before network",
        )

    orchestrator.execute_reply_claim = execute_user_reply  # type: ignore[method-assign]
    result = orchestrator.run_tick()

    assert executed == [reply_id]
    assert result["enqueue"] == {"scanned": 0, "eligible": 0, "created": 0}
    assert result["work"] is None
    assert store.list_work_items()[0]["status"] == "pending"


def test_unresolved_inbound_reply_preempts_platform_work_but_allows_public_research(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_inbound_interrupt",
            company_name="入站公司",
            job_title="Agent工程师",
        )
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-10T10:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "conversation_inbound_interrupt",
                    "recruiterName": "庞女士",
                    "companyName": "入站公司",
                    "jobTitle": "Agent工程师",
                    "unreadCount": 1,
                    "lastMessage": {
                        "direction": "recruiter",
                        "text": "你好，可以聊聊吗",
                        "externalMessageId": "inbound_interrupt_one",
                        "timeText": "2026-08-10T10:00:00+00:00",
                    },
                }
            ],
        }
    )
    store.enqueue(
        opportunity_id="job_application_waits",
        campaign_id="campaign_waits",
        dedupe_key="9" * 64,
        priority=100,
    )
    calls: list[str] = []

    class _Discovery:
        def execute_next(self, *args, **kwargs):
            calls.append("discovery")
            raise AssertionError("入站消息存在时不得执行岗位发现")

    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=True,
            inbox_sync_enabled=False,
            execution_enabled=False,
        ),
        discovery_service=_Discovery(),  # type: ignore[arg-type]
        passive_job_sync=lambda: calls.append("passive") or {},
        research_execution=lambda: calls.append("research") or {},
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    result = orchestrator.run_tick()

    assert calls == ["research"]
    assert result["inboundAttention"]["required"] is True
    assert result["discovery"]["status"] == "preempted_by_inbound_reply"
    assert result["passiveJobs"]["status"] == "preempted_by_inbound_reply"
    assert result["research"] == {}
    assert result["work"] is None
    assert store.list_work_items()[0]["status"] == "pending"


def test_automatic_with_review_executes_only_after_one_item_is_human_approved(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    waiting, _ = store.enqueue(
        opportunity_id="job_reviewed_application",
        campaign_id="campaign_reviewed_application",
        dedupe_key="e" * 64,
        priority=100,
        initial_status="awaiting_human_approval",
    )
    platform = PlatformApplicationPreviewService(repository)
    _enable_external_writes(platform)
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=platform,
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=True,
            execution_mode="automatic_with_review",
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )
    executed: list[str] = []

    def execute_reviewed(item, token):
        executed.append(item.work_item_id)
        return store.finish_claim(
            item.work_item_id,
            token,
            status="manual_review",
            outcome="test stopped before network",
        ).to_dict()

    orchestrator.execute_claim = execute_reviewed  # type: ignore[method-assign]

    before_approval = orchestrator.run_tick()
    store.approve_work_item(waiting.work_item_id)
    after_approval = orchestrator.run_tick()

    assert before_approval["work"] is None
    assert executed == [waiting.work_item_id]
    assert after_approval["work"]["status"] == "manual_review"


def test_application_writeback_failure_stays_reconciliation_pending(
    tmp_path,
    monkeypatch,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_reconciliation",
            company_name="甲公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/reconcile.html",
        )
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    business_key = store.work_dedupe_key(
        platform="boss_jobs_candidate",
        account_scope="project_browser_profile:boss_jobs",
        stable_target="reconcile",
        action_kind="application",
        target_fingerprint="f" * 64,
    )
    item, _ = store.enqueue(
        opportunity_id="job_reconciliation",
        campaign_id="campaign_a",
        dedupe_key=business_key,
        business_key=business_key,
        priority=90,
    )
    claimed, token = store.claim_next()
    store.update_claim(
        claimed.work_item_id,
        token,
        stage="external_execution",
        external_started=True,
    )
    pending = store.finish_claim(
        claimed.work_item_id,
        token,
        status="reconciliation_pending",
        outcome="platform_confirmed_success",
    )
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )
    original_upsert = repository.upsert_opportunity

    def fail_writeback(_opportunity) -> None:
        raise sqlite3.OperationalError("injected career write failure")

    monkeypatch.setattr(repository, "upsert_opportunity", fail_writeback)
    failed = orchestrator._attempt_application_reconciliation(pending)

    assert failed["status"] == "reconciliation_pending"
    assert "career_writeback_failed" in str(failed["last_error"])
    duplicate, created = store.enqueue(
        opportunity_id="job_reconciliation",
        campaign_id="campaign_b",
        dedupe_key=business_key,
        business_key=business_key,
        priority=100,
    )
    assert created is False
    assert duplicate.work_item_id == item.work_item_id

    monkeypatch.setattr(repository, "upsert_opportunity", original_upsert)
    reconciled = orchestrator.reconcile_pending_outcomes()

    assert reconciled["applicationResolved"] == 1
    assert store.list_work_items()[0]["status"] == "completed"
    assert (
        repository.get_opportunity("job_reconciliation").status
        is ApplicationStatus.APPLIED
    )


def test_hr_writeback_failure_stays_reconciliation_pending(
    tmp_path,
    monkeypatch,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_hr_reconciliation",
            company_name="甲公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/hr-reconcile.html",
        )
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-01T01:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "conversation_hr_reconciliation",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI工程师",
                    "unreadCount": 1,
                    "lastMessage": {
                        "direction": "recruiter",
                        "text": "您好，有兴趣了解吗",
                        "externalMessageId": "message_hr_reconciliation",
                        "timeText": "2026-08-01T01:00:00+00:00",
                    },
                }
            ],
        }
    )
    reply_id = str(store.list_reply_queue()[0]["reply_id"])
    store.update_reply(
        reply_id,
        status="ready_for_automation",
        risk_level="low",
        reason="低风险",
        reply_text="您好，我有兴趣。",
        opportunity_id="job_hr_reconciliation",
    )
    claimed, token = store.claim_next_reply()
    pending = store.finish_reply_claim(
        str(claimed["reply_id"]),
        token,
        status="reconciliation_pending",
        reason="platform_confirmed_success",
    )
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )
    original_add_event = repository.add_event

    def fail_event(*_args, **_kwargs) -> int:
        raise sqlite3.OperationalError("injected event write failure")

    monkeypatch.setattr(repository, "add_event", fail_event)
    failed = orchestrator._attempt_reply_reconciliation(pending)

    assert failed["status"] == "reconciliation_pending"
    assert "career_writeback_failed" in str(failed["reason"])
    assert store.claim_next_reply() is None

    monkeypatch.setattr(repository, "add_event", original_add_event)
    reconciled = orchestrator.reconcile_pending_outcomes()

    assert reconciled["replyResolved"] == 1
    assert store.get_reply(reply_id)["status"] == "sent"


def test_config_rejects_unbounded_or_too_fast_monitoring() -> None:
    try:
        CandidateAutomationConfig(poll_seconds=1).validate()
    except ValueError as exc:
        assert "轮询间隔" in str(exc)
    else:
        raise AssertionError("全天监控不能使用无界高频轮询")

    try:
        CandidateAutomationConfig(
            discovery_minimum_interval_seconds=60
        ).validate()
    except ValueError as exc:
        assert "岗位探索间隔" in str(exc)
    else:
        raise AssertionError("主动岗位探索不能退化为高频刷新")


def test_forever_loop_releases_single_owner_and_heartbeat_after_bounded_run(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=False,
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    result = orchestrator.run_forever(maximum_ticks=1)

    assert result["ticks"] == 1
    assert store.runtime_status()["ownerId"] == ""


def test_discovery_failure_enters_backoff_instead_of_retrying_every_tick(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)

    class FailingDiscovery:
        calls = 0

        def execute_next(self, **_kwargs):
            self.calls += 1
            raise RuntimeError("temporary browser failure")

    discovery = FailingDiscovery()
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=True,
            inbox_sync_enabled=False,
            execution_enabled=False,
        ),
        discovery_service=discovery,
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
        boss_access_controller=_enabled_boss_access(store),
    )

    first = orchestrator.run_tick()
    second = orchestrator.run_tick()

    assert first["discovery"]["status"] == "failed"
    # A recoverable read-only discovery failure cools down only that
    # subsystem.  The autonomous read runtime remains available for other
    # local work and for the next scheduled attempt.
    assert second["status"] == "completed"
    assert second["discovery"]["status"] == "cooldown"
    assert second["discovery"]["nextAttemptAt"]
    assert discovery.calls == 1


def test_successful_platform_discovery_is_scheduled_between_ticks(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)

    class Discovery:
        calls = 0
        headless_values: list[bool] = []

        def execute_next(self, **kwargs):
            self.calls += 1
            self.headless_values.append(bool(kwargs["headless"]))
            return SimpleNamespace(
                completed=False,
                detected=3,
                created=2,
                updated=1,
                direction="AI Agent",
            )

    discovery = Discovery()
    passive_calls: list[int] = []
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=True,
            inbox_sync_enabled=False,
            execution_enabled=False,
        ),
        discovery_service=discovery,
        passive_job_sync=lambda: {
            "status": "ok",
            "call": passive_calls.append(1) or len(passive_calls),
        },
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
        boss_access_controller=_enabled_boss_access(store),
    )

    first = orchestrator.run_tick()
    second = orchestrator.run_tick()

    assert first["discovery"]["created"] == 2
    assert second["discovery"]["status"] == "scheduled"
    assert discovery.calls == 1
    assert discovery.headless_values == [False]
    assert len(passive_calls) == 2


def test_discovery_verification_trips_shared_one_hour_browser_circuit(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)

    class VerificationDiscovery:
        @staticmethod
        def execute_next(**_kwargs):
            raise BossVerificationRequired("需要人工安全验证")

    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=True,
            inbox_sync_enabled=False,
            execution_enabled=False,
        ),
        discovery_service=VerificationDiscovery(),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
        boss_access_controller=_enabled_boss_access(store),
    )

    result = orchestrator.run_tick()
    health = store.list_subsystem_health()

    assert result["discovery"]["status"] == "manual_action_required"
    assert health["boss_platform_active_browser"]["status"] == (
        "manual_action_required"
    )
    assert not store.subsystem_ready("boss_platform_active_browser")


def test_many_offline_ticks_remain_idempotent_and_never_claim_external_work(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=False,
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    for _ in range(250):
        result = orchestrator.run_tick()

    assert result["status"] == "completed"
    assert result["work"] is None
    assert result["replyWork"] is None
    assert store.list_work_items() == []
    assert len(store.list_metrics_snapshots()) == 1


def test_tick_prepares_replies_before_continuing_independent_research(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    order: list[str] = []

    class ReplyQueue:
        @staticmethod
        def prepare_pending() -> dict[str, int]:
            order.append("reply")
            return {"prepared": 0}

    def research() -> dict[str, object]:
        order.append("research")
        return {"status": "complete"}

    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=PlatformApplicationPreviewService(repository),
        config=CandidateAutomationConfig(
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=False,
        ),
        research_execution=research,
        reply_queue_service=ReplyQueue(),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    result = orchestrator.run_tick()

    assert order == ["reply", "research"]
    assert result["research"]["status"] == "complete"


def test_tick_connects_scoring_draft_request_and_successful_auto_executor(
    tmp_path,
    monkeypatch,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="测试候选人",
            education="硕士",
            major="自动化",
            target_roles=["AI工程师"],
            preferred_cities=["北京"],
            skills=["Python", "PyTorch", "Agent"],
            projects="机器人智能体项目",
            career_goal="从事AI研发",
        )
    )
    _confirm_test_skill_evidence(
        repository,
        title="Synthetic full-fit Agent project",
        skills=[
            "Python",
            "PyTorch",
            "Agent",
            "模型训练",
            "模型评测",
            "模型部署",
            "监控",
            "数据闭环",
        ],
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI工程师",
            city="北京",
            employment_type="全职",
            source_url="https://www.zhipin.com/job_detail/a.html",
            salary_text="18-25K",
            jd_text=(
                "负责使用Python和PyTorch开发Agent智能体，完成模型训练、评测、"
                "部署、监控和数据闭环建设。" * 5
            ),
            company_stage="成长型企业",
            industry_outlook="AI应用持续增长",
            work_schedule="双休",
            interview_format="线上两轮",
                written_test="无笔试",
                interview_difficulty="中等",
                field_provenance={
                    "source_url": {
                        "source": "boss_browser_companion",
                        "userOpenedSnapshot": True,
                    }
                },
            )
    )
    platform = PlatformApplicationPreviewService(repository)
    _enable_external_writes(platform)
    from datetime import datetime, timedelta, timezone

    platform.create_automation_campaign(
        opportunity_id="job_a",
        job_title_terms=["AI工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=24)
        ).isoformat(),
        max_applications=10,
        max_hr_messages=10,
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    store.set_runtime_state(enabled=True, paused=False)
    observed_requests = []

    def executor(request_path, _result_path):
        observed_requests.append(request_path)
        return 0, {"submission": {"status": "succeeded"}}

    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=platform,
        config=CandidateAutomationConfig(
            minimum_total_score=0,
            minimum_fit_score=0,
            maximum_blocking_gaps=20,
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=True,
            execution_mode="full_automatic",
        ),
        executor=executor,
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )
    orchestrator.reply_execution_service.create_initial_outreach_request = (  # type: ignore[method-assign]
        lambda draft_id, *, campaign_id: {
            "draftId": draft_id,
            "expectedOutcomeText": "您好，我做过可验证的智能体项目。",
            "desktopBinding": {
                "conversationId": "initial_outreach:job_a",
                "recruiterName": "招聘者",
                "companyName": "甲公司",
                "jobTitle": "AI工程师",
            },
            "approvalBinding": {
                "expectedActionKind": "hr_message",
                "automationCampaignId": campaign_id,
            },
        }
    )
    monkeypatch.setattr(
        orchestrator_module,
        "load_current_company_specific_outreach",
        lambda repository, opportunity_id: {
            "message": "synthetic validated company-specific outreach"
        },
    )

    result = orchestrator.run_tick()

    assert result["enqueue"]["created"] == 1
    assert result["work"]["status"] == "completed"
    assert len(observed_requests) == 2
    assert all(path.is_file() for path in observed_requests)
    request = observed_requests[0].read_text(encoding="utf-8")
    assert '"authorizationMode": "automation_campaign"' in request
    assert (
        repository.get_opportunity("job_a").status
        is ApplicationStatus.HR_CHAT
    )
    event_types = {event.event_type for event in repository.list_events("job_a")}
    assert "application_submitted" in event_types
    assert "candidate_initial_outreach_sent" in event_types
    assert store.list_conversations(limit=10)[0]["opportunity_id"] == "job_a"


def test_fresh_graduate_experience_stretch_requires_manual_review_before_enqueue(
    tmp_path,
) -> None:
    from datetime import datetime, timedelta, timezone

    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="应届候选人",
            education="本科",
            graduation_year="2026",
            target_roles=["AI Agent工程师"],
            preferred_cities=["北京"],
            skills=["Python", "FastAPI", "Agent", "RAG"],
            projects="完成过AI Agent、RAG知识库与自动化工作流项目。",
            work_experience="应届毕业生，0年全职相关工作经验",
            salary_min_k=10,
            career_goal="从事企业AI智能体落地",
        )
    )
    _confirm_test_skill_evidence(
        repository,
        title="Synthetic fresh-graduate Agent project",
        skills=[
            "Python",
            "FastAPI",
            "Agent",
            "AI Agent",
            "RAG",
            "自动化工作流",
        ],
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "fresh_graduate_stretch",
            company_name="成长型企业",
            job_title="AI Agent工程师",
            city="北京",
            employment_type="全职",
            source_url="https://www.zhipin.com/job_detail/stretch.html",
            salary_text="15-25K",
            jd_text=(
                "本科及以上，全职，1-3年相关工作经验；"
                "负责使用Python和FastAPI开发AI Agent、RAG知识库与自动化工作流。"
            ),
            company_stage="成长型企业",
            industry_outlook="企业AI应用持续增长",
            work_schedule="双休",
            interview_format="线上两轮",
            written_test="无笔试",
            interview_difficulty="中等",
        )
    )
    platform = PlatformApplicationPreviewService(repository)
    _enable_external_writes(platform)
    platform.create_automation_campaign(
        opportunity_id="fresh_graduate_stretch",
        job_title_terms=["AI Agent工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=24)
        ).isoformat(),
        max_applications=10,
        max_hr_messages=10,
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=platform,
        config=CandidateAutomationConfig(
            minimum_total_score=0,
            minimum_fit_score=0,
            maximum_blocking_gaps=20,
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=True,
            execution_mode="full_automatic",
        ),
        executor=lambda _request, _result: (_ for _ in ()).throw(
            AssertionError("冲刺岗位未经人工复核不得自动执行")
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    enqueue = orchestrator.enqueue_eligible_opportunities()
    assessment = repository.get_assessment("fresh_graduate_stretch")

    assert assessment is not None
    assert assessment.application_lane == "stretch"
    assert assessment.gate_state == "review"
    assert assessment.exclusion_reasons == []
    assert any(
        "当前只能核实约0年" in reason
        for reason in assessment.application_lane_reasons
    )
    assert not any(
        "当前只能核实约0年" in gap
        for gap in assessment.blocking_gaps
    )
    assert enqueue == {"scanned": 1, "eligible": 0, "created": 0}
    assert store.list_work_items() == []


def test_relaxed_automation_thresholds_do_not_override_salary_floor(
    tmp_path,
) -> None:
    from datetime import datetime, timedelta, timezone

    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="应届候选人",
            education="本科",
            graduation_year="2026",
            target_roles=["AI Agent工程师"],
            preferred_cities=["北京"],
            skills=["Python", "Agent", "RAG"],
            projects="完成过AI Agent与RAG项目。",
            work_experience="应届毕业生，0年全职相关工作经验",
            salary_min_k=10,
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "salary_floor_guard",
            company_name="成长型企业",
            job_title="AI Agent工程师",
            city="北京",
            employment_type="全职",
            source_url="https://www.zhipin.com/job_detail/salary-floor.html",
            salary_text="8-9K",
            jd_text=(
                "本科及以上，全职，1-3年相关工作经验；"
                "负责使用Python开发AI Agent与RAG知识库。"
            ),
            company_stage="成长型企业",
            industry_outlook="企业AI应用持续增长",
            work_schedule="双休",
            interview_format="线上两轮",
            written_test="无笔试",
            interview_difficulty="中等",
        )
    )
    platform = PlatformApplicationPreviewService(repository)
    _enable_external_writes(platform)
    platform.create_automation_campaign(
        opportunity_id="salary_floor_guard",
        job_title_terms=["AI Agent工程师"],
        expires_at=(
            datetime.now(timezone.utc) + timedelta(hours=24)
        ).isoformat(),
        max_applications=10,
        max_hr_messages=10,
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    orchestrator = CandidateAutomationOrchestrator(
        repository=repository,
        store=store,
        platform_service=platform,
        config=CandidateAutomationConfig(
            minimum_total_score=0,
            minimum_fit_score=0,
            maximum_blocking_gaps=20,
            discovery_enabled=False,
            inbox_sync_enabled=False,
            execution_enabled=True,
            execution_mode="full_automatic",
        ),
        executor=lambda _request, _result: (_ for _ in ()).throw(
            AssertionError("薪资低于底线的岗位不得自动执行")
        ),
        runtime_directory=tmp_path / "runtime",
        repository_root=tmp_path,
    )

    enqueue = orchestrator.enqueue_eligible_opportunities()
    assessment = repository.get_assessment("salary_floor_guard")

    assert assessment is not None
    assert assessment.scorecard["salary"]["status"] == "excluded"
    assert assessment.gate_state == "excluded"
    assert any("薪资" in reason for reason in assessment.exclusion_reasons)
    assert enqueue == {"scanned": 1, "eligible": 0, "created": 0}
    assert store.list_work_items() == []
