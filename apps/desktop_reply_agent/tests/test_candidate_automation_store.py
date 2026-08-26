from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from desktop_reply_agent.candidate_automation_store import (
    CANDIDATE_AUTOMATION_SCHEMA_VERSION,
    CandidateAutomationStore,
)


def _store(tmp_path) -> CandidateAutomationStore:
    return CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")


def test_additive_schema_upgrade_creates_consistent_backup(tmp_path) -> None:
    database = tmp_path / "candidate_automation.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE legacy_fact(value TEXT NOT NULL)")
        connection.execute("INSERT INTO legacy_fact VALUES ('preserved')")
        connection.execute("PRAGMA user_version = 1")

    CandidateAutomationStore(database)

    backups = list(
        (tmp_path / "backups").glob(
            f"candidate_automation_before_v{CANDIDATE_AUTOMATION_SCHEMA_VERSION}_*.sqlite3"
        )
    )
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as connection:
        assert connection.execute("SELECT value FROM legacy_fact").fetchone()[0] == "preserved"
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1


def test_runtime_starts_disabled_paused_and_has_single_owner_lease(tmp_path) -> None:
    store = _store(tmp_path)

    assert store.runtime_status()["enabled"] is False
    assert store.runtime_status()["paused"] is True
    assert store.load_settings()["hrReplyExecutionEnabled"] is False
    assert store.acquire_owner("worker_a") is True
    assert store.acquire_owner("worker_b") is False
    assert store.heartbeat_owner("worker_a") is True
    store.release_owner("worker_a")
    assert store.acquire_owner("worker_b") is True


def test_work_queue_is_idempotent_and_claim_token_is_required(tmp_path) -> None:
    store = _store(tmp_path)
    dedupe_key = "a" * 64

    first, created = store.enqueue(
        opportunity_id="job_a",
        campaign_id="campaign_a",
        dedupe_key=dedupe_key,
        priority=88,
    )
    duplicate, duplicate_created = store.enqueue(
        opportunity_id="job_a",
        campaign_id="campaign_a",
        dedupe_key=dedupe_key,
        priority=50,
    )
    claimed, token = store.claim_next()

    assert created is True
    assert duplicate_created is False
    assert duplicate.work_item_id == first.work_item_id
    assert claimed.work_item_id == first.work_item_id
    with pytest.raises(PermissionError, match="租约"):
        store.finish_claim(
            claimed.work_item_id,
            "wrong-token",
            status="completed",
            outcome="不应成功",
        )
    completed = store.finish_claim(
        claimed.work_item_id,
        token,
        status="completed",
        outcome="页面确认成功",
    )
    assert completed.status == "completed"
    assert store.claim_next() is None


def test_restart_never_retries_unknown_external_action(tmp_path) -> None:
    database = tmp_path / "candidate_automation.sqlite3"
    store = CandidateAutomationStore(database)
    item, _ = store.enqueue(
        opportunity_id="job_a",
        campaign_id="campaign_a",
        dedupe_key="b" * 64,
        priority=80,
    )
    claimed, token = store.claim_next()
    store.update_claim(
        claimed.work_item_id,
        token,
        stage="external_execution",
        external_started=True,
    )
    expired = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    ).isoformat()
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            UPDATE candidate_automation_work_items
            SET lease_expires_at = ? WHERE work_item_id = ?
            """,
            (expired, item.work_item_id),
        )

    recovered = CandidateAutomationStore(database).list_work_items()[0]

    assert recovered["status"] == "manual_review"
    assert "outcome_unknown" in recovered["last_error"]


def _snapshot(message_text: str, *, message_id: str, observed_at: str) -> dict:
    return {
        "observedAt": observed_at,
        "conversations": [
            {
                "conversationId": "conversation_a",
                "recruiterName": "王女士",
                "companyName": "甲公司",
                "jobTitle": "AI工程师",
                "unreadCount": 1,
                "lastMessage": {
                    "direction": "recruiter",
                    "text": message_text,
                    "externalMessageId": message_id,
                    "timeText": observed_at,
                },
            }
        ],
        "activeConversation": None,
    }


def test_inbox_baseline_does_not_reply_and_newer_message_supersedes_old_queue(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    store.record_inbox_snapshot(
        _snapshot(
            "历史消息",
            message_id="message_1",
            observed_at="2026-07-26T01:00:00+00:00",
        ),
        enqueue_replies=False,
    )
    assert store.list_reply_queue() == []

    store.record_inbox_snapshot(
        _snapshot(
            "您好，有兴趣了解吗",
            message_id="message_2",
            observed_at="2026-07-26T02:00:00+00:00",
        )
    )
    store.record_inbox_snapshot(
        _snapshot(
            "什么时候方便面试",
            message_id="message_3",
            observed_at="2026-07-26T03:00:00+00:00",
        )
    )

    queue = store.list_reply_queue()
    assert {item["status"] for item in queue} == {"superseded", "needs_draft"}
    assert queue[1]["trigger_message_text"] == "什么时候方便面试"
    conversations = store.list_conversations()
    assert conversations[0]["platform_id"] == "boss_jobs_candidate"
    assert conversations[0]["message_count"] == 3
    assert conversations[0]["pending_reply_count"] == 1
    messages = store.list_conversation_messages("conversation_a")
    assert [item["message_text"] for item in messages] == [
        "历史消息",
        "您好，有兴趣了解吗",
        "什么时候方便面试",
    ]


def test_same_platform_conversation_id_isolated_by_account_scope(tmp_path) -> None:
    store = _store(tmp_path)

    def snapshot(account_scope: str, company_name: str, external_id: str) -> dict:
        return {
            "platformId": "boss_jobs_candidate",
            "accountScope": account_scope,
            "observedAt": "2026-08-15T02:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "shared-platform-conversation",
                    "recruiterName": "Recruiter",
                    "companyName": company_name,
                    "jobTitle": "Agent Engineer",
                    "unreadCount": 1,
                    "lastMessage": {
                        "direction": "recruiter",
                        "text": "Please share your resume",
                        "externalMessageId": external_id,
                        "observedAt": "2026-08-15T02:00:00+00:00",
                    },
                }
            ],
        }

    store.record_inbox_snapshot(
        snapshot("project_browser_profile:boss_jobs_candidate:account-a", "Company A", "same-id")
    )
    store.record_inbox_snapshot(
        snapshot("project_browser_profile:boss_jobs_candidate:account-b", "Company B", "same-id")
    )

    conversations = store.list_conversations(limit=10)
    replies = store.list_reply_queue(limit=10)
    assert len(conversations) == 2
    assert len({item["conversation_id"] for item in conversations}) == 2
    assert {item["platform_conversation_id"] for item in conversations} == {
        "shared-platform-conversation"
    }
    assert {item["account_scope"] for item in conversations} == {
        "project_browser_profile:boss_jobs_candidate:account-a",
        "project_browser_profile:boss_jobs_candidate:account-b",
    }
    assert len(replies) == 2
    assert len({item["trigger_message_key"] for item in replies}) == 2


def test_bound_conversation_conflicting_company_is_quarantined(tmp_path) -> None:
    store = _store(tmp_path)
    account_scope = "project_browser_profile:boss_jobs_candidate:account-a"
    first = {
        "platformId": "boss_jobs_candidate",
        "accountScope": account_scope,
        "observedAt": "2026-08-15T02:00:00+00:00",
        "conversations": [
            {
                "conversationId": "platform-conversation",
                "recruiterName": "Recruiter",
                "companyName": "Company A",
                "jobTitle": "Agent Engineer",
                "lastMessage": {
                    "direction": "recruiter",
                    "text": "Hello",
                    "externalMessageId": "message-a",
                },
            }
        ],
    }
    store.record_inbox_snapshot(first)
    local_id = store.resolve_conversation_id(
        platform_id="boss_jobs_candidate",
        account_scope=account_scope,
        platform_conversation_id="platform-conversation",
    )
    assert store.bind_conversation_opportunity(local_id, "opportunity-a") is True

    changed = dict(first)
    changed["observedAt"] = "2026-08-15T02:01:00+00:00"
    changed["conversations"] = [
        {
            **first["conversations"][0],
            "companyName": "Company B",
            "lastMessage": {
                "direction": "recruiter",
                "text": "New message",
                "externalMessageId": "message-b",
            },
        }
    ]
    store.record_inbox_snapshot(changed)

    conversation = next(
        item for item in store.list_conversations(limit=10)
        if item["conversation_id"] == local_id
    )
    assert conversation["status"] == "identity_conflict"
    assert conversation["company_name"] == "Company A"


def test_conversation_message_limit_returns_latest_window_in_stable_order(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    observed_at = "2026-07-31T01:00:00+00:00"
    messages = [
        {
            "direction": (
                "candidate"
                if index == 0
                else "recruiter"
                if index == 1004
                else "unknown"
            ),
            "text": f"message_{index:04d}",
            "externalMessageId": f"message_id_{index:04d}",
            "observedAt": observed_at,
            "timeText": "10:30",
        }
        for index in range(1005)
    ]

    store.record_inbox_snapshot(
        {
            "observedAt": observed_at,
            "conversations": [
                {
                    "conversationId": "long_conversation",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI工程师",
                    "messages": messages,
                }
            ],
        },
        enqueue_replies=False,
    )

    recent = store.list_conversation_messages("long_conversation", 1000)
    activity = store.conversation_reply_activity("long_conversation")

    assert len(recent) == 1000
    assert recent[0]["message_text"] == "message_0005"
    assert recent[-1]["message_text"] == "message_1004"
    assert [item["ingestion_order"] for item in recent] == sorted(
        item["ingestion_order"] for item in recent
    )
    assert activity["replyState"] == "replied"
    assert activity["candidateMessageCount"] == 1
    assert activity["recruiterMessageCount"] == 1
    assert activity["replyCount"] == 1


def test_baseline_clock_only_reply_is_historical_not_recent(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    observed_at = "2026-07-31T08:00:00+00:00"
    store.record_inbox_snapshot(
        {
            "observedAt": observed_at,
            "conversations": [
                {
                    "conversationId": "historical_conversation",
                    "recruiterName": "李女士",
                    "companyName": "乙公司",
                    "jobTitle": "智能体工程师",
                    "messages": [
                        {
                            "direction": "candidate",
                            "text": "您好，我想了解这个岗位。",
                            "externalMessageId": "candidate_1",
                            "observedAt": observed_at,
                            "timeText": "10:29",
                        },
                        {
                            "direction": "recruiter",
                            "text": "您好，可以发一份简历。",
                            "externalMessageId": "recruiter_1",
                            "observedAt": observed_at,
                            "timeText": "10:30",
                        },
                    ],
                }
            ],
        },
        enqueue_replies=False,
    )

    messages = store.list_conversation_messages("historical_conversation")
    activity = store.conversation_reply_activity("historical_conversation")

    assert [item["direction"] for item in messages] == [
        "candidate",
        "recruiter",
    ]
    assert all(item["is_baseline"] == 1 for item in messages)
    assert messages[-1]["platform_time_text"] == "10:30"
    assert messages[-1]["platform_sent_at"] == ""
    assert activity["replyState"] == "replied"
    assert activity["replyCount"] == 1
    assert activity["lastReplyAt"] == ""


def test_pre_provenance_messages_migrate_as_historical_baseline(
    tmp_path,
) -> None:
    database = tmp_path / "candidate_automation.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE candidate_messages (
                message_fingerprint TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                direction TEXT NOT NULL,
                message_text TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO candidate_messages VALUES (
                'candidate_message',
                'legacy_conversation',
                'candidate',
                '您好，我想了解这个岗位。',
                '2026-07-31T08:00:00+00:00',
                '2026-07-31T08:00:00+00:00'
            );
            INSERT INTO candidate_messages VALUES (
                'recruiter_message',
                'legacy_conversation',
                'recruiter',
                '您好，可以发一份简历。',
                '2026-07-31T08:00:00+00:00',
                '2026-07-31T08:00:00+00:00'
            );
            """
        )

    store = CandidateAutomationStore(database)
    messages = store.list_conversation_messages("legacy_conversation")
    activity = store.conversation_reply_activity("legacy_conversation")

    assert all(item["is_baseline"] == 1 for item in messages)
    assert activity["replyState"] == "replied"
    assert activity["lastReplyAt"] == ""


def test_confirmed_message_counts_are_business_actions_not_snapshot_rows(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-09T01:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "ordinary_snapshot",
                    "recruiterName": "王女士",
                    "companyName": "甲公司",
                    "jobTitle": "AI工程师",
                    "messages": [{
                        "direction": "candidate",
                        "text": "历史候选人消息",
                        "externalMessageId": "ordinary_candidate_1",
                    }],
                }
            ],
        },
        enqueue_replies=False,
    )
    arguments = {
        "conversation_id": "initial_outreach:job_a",
        "opportunity_id": "job_a",
        "recruiter_name": "李女士",
        "company_name": "乙公司",
        "job_title": "智能体工程师",
        "message_text": "经页面确认的首聊",
        "platform_confirmation_ref": "preview_a",
        "action_type": "first_outreach",
        "observed_at": "2026-08-09T02:00:00+00:00",
    }
    store.record_confirmed_outgoing_message(**arguments)
    store.record_confirmed_outgoing_message(**arguments)

    counts = store.confirmed_external_action_counts()
    projection = store.confirmed_external_action_projection()
    messages = store.list_conversation_messages("initial_outreach:job_a")

    assert counts == {"applications": 0, "hrMessages": 1}
    assert projection["byActionType"]["first_outreach"] == 1
    assert projection["byActionType"]["recruiter_reply"] == 0
    assert projection["total"] == 1
    assert len(messages) == 1
    assert messages[0]["message_origin"] == "platform_confirmed"
    assert messages[0]["action_type"] == "first_outreach"
    assert messages[0]["platform_confirmation_ref"] == "preview_a"


def test_legacy_synthetic_initial_outreach_backfills_confirmed_provenance(
    tmp_path,
) -> None:
    database = tmp_path / "candidate_automation.sqlite3"
    store = CandidateAutomationStore(database)
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-08T01:00:00+00:00",
            "conversations": [
                {
                    "conversationId": "initial_outreach:legacy_job",
                    "recruiterName": "赵女士",
                    "companyName": "丙公司",
                    "jobTitle": "AI Agent工程师",
                    "messages": [{
                        "direction": "candidate",
                        "text": "历史已确认首聊",
                        "externalMessageId": "legacy_preview",
                    }],
                }
            ],
        },
        enqueue_replies=False,
    )
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            UPDATE candidate_messages
            SET message_origin = 'observed_snapshot',
                action_type = '', platform_confirmation_ref = ''
            """
        )

    reopened = CandidateAutomationStore(database)
    message = reopened.list_conversation_messages(
        "initial_outreach:legacy_job"
    )[0]

    assert reopened.confirmed_external_action_counts()["hrMessages"] == 1
    assert message["message_origin"] == "platform_confirmed"
    assert message["action_type"] == "first_outreach"


def _confirmed_first_outreach(
    store: CandidateAutomationStore,
    *,
    conversation_id: str = "follow_up_conversation",
    opportunity_id: str = "follow_up_job",
) -> None:
    store.record_confirmed_outgoing_message(
        conversation_id=conversation_id,
        opportunity_id=opportunity_id,
        recruiter_name="周女士",
        company_name="证据公司",
        job_title="Agent工程师",
        message_text="首聊原文",
        platform_confirmation_ref=f"preview:{conversation_id}",
        action_type="first_outreach",
        observed_at="2026-08-09T01:00:00+00:00",
    )


def test_follow_up_plan_is_local_state_bound_and_idempotent(tmp_path) -> None:
    store = _store(tmp_path)
    _confirmed_first_outreach(store)
    arguments = {
        "conversation_id": "follow_up_conversation",
        "opportunity_id": "follow_up_job",
        "sequence_number": 1,
        "message_text": "我补充了一个有界演示，覆盖异常状态与审计回放。",
        "new_signal_summary": "新增可复核演示与测试记录",
        "evidence_refs": ["outputs/demo_report.md", "test_follow_up_guard"],
        "not_before_at": "2026-08-12T01:00:00+00:00",
    }

    first, created = store.create_follow_up_plan(**arguments)
    duplicate, duplicate_created = store.create_follow_up_plan(**arguments)

    assert created is True
    assert duplicate_created is False
    assert duplicate["follow_up_id"] == first["follow_up_id"]
    assert first["action_type"] == "follow_up_1"
    assert first["external_write"] is False
    assert first["status"] == "local_draft"
    assert first["evidence_refs"] == [
        "outputs/demo_report.md",
        "test_follow_up_guard",
    ]
    with pytest.raises(ValueError, match="different plan"):
        store.create_follow_up_plan(
            **{**arguments, "message_text": "另一条同序号草稿"}
        )


def test_follow_up_requires_sequence_new_signal_and_no_recruiter_reply(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    _confirmed_first_outreach(store)
    with pytest.raises(ValueError, match="sequence"):
        store.create_follow_up_plan(
            conversation_id="follow_up_conversation",
            opportunity_id="follow_up_job",
            sequence_number=2,
            message_text="不允许越级的第二次跟进",
            new_signal_summary="新增证据",
            evidence_refs=["evidence:new"],
        )
    with pytest.raises(ValueError, match="repeat"):
        store.create_follow_up_plan(
            conversation_id="follow_up_conversation",
            opportunity_id="follow_up_job",
            sequence_number=1,
            message_text="首聊原文",
            new_signal_summary="新增证据",
            evidence_refs=["evidence:new"],
        )

    _confirmed_first_outreach(
        store,
        conversation_id="replied_conversation",
        opportunity_id="replied_job",
    )
    store.record_inbox_snapshot(
        {
            "observedAt": "2026-08-09T02:00:00+00:00",
            "conversations": [{
                "conversationId": "replied_conversation",
                "recruiterName": "周女士",
                "companyName": "证据公司",
                "jobTitle": "Agent工程师",
                "messages": [{
                    "direction": "recruiter",
                    "text": "请把演示发我看看",
                    "externalMessageId": "inbound_after_outreach",
                    "observedAt": "2026-08-09T02:00:00+00:00",
                }],
            }],
        },
        enqueue_replies=False,
    )
    with pytest.raises(ValueError, match="recruiter has replied"):
        store.create_follow_up_plan(
            conversation_id="replied_conversation",
            opportunity_id="replied_job",
            sequence_number=1,
            message_text="此时不应继续主动跟进",
            new_signal_summary="新增证据",
            evidence_refs=["evidence:new"],
        )


def test_follow_up_rejects_template_pressure_and_multiple_questions(tmp_path) -> None:
    store = _store(tmp_path)
    _confirmed_first_outreach(store)
    common = {
        "conversation_id": "follow_up_conversation",
        "opportunity_id": "follow_up_job",
        "sequence_number": 1,
        "new_signal_summary": "新增岗位相关测试结果",
        "evidence_refs": ["evidence:new-test-result"],
    }
    with pytest.raises(ValueError, match="template phrase"):
        store.create_follow_up_plan(
            **common,
            message_text="再次打扰，补充一项测试结果，期待您的回复。",
        )
    with pytest.raises(ValueError, match="at most one question"):
        store.create_follow_up_plan(
            **common,
            message_text="您还在看这个岗位吗？我可以把测试报告发您吗？",
        )


def test_reply_claim_is_token_bound_and_unknown_external_outcome_is_not_retried(
    tmp_path,
) -> None:
    database = tmp_path / "candidate_automation.sqlite3"
    store = CandidateAutomationStore(database)
    store.record_inbox_snapshot(
        _snapshot(
            "您好，有兴趣了解吗",
            message_id="reply_claim_message",
            observed_at="2026-07-26T04:00:00+00:00",
        )
    )
    reply_id = str(store.list_reply_queue()[0]["reply_id"])
    store.update_reply(
        reply_id,
        status="ready_for_automation",
        risk_level="low",
        reason="低风险",
        reply_text="您好，我有兴趣。",
        opportunity_id="job_a",
    )
    claimed, token = store.claim_next_reply()
    assert claimed["reply_id"] == reply_id
    with pytest.raises(PermissionError, match="租约"):
        store.update_reply_claim(
            reply_id,
            "wrong-token",
            external_started=True,
        )
    store.update_reply_claim(reply_id, token, external_started=True)
    expired = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    ).isoformat()
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            UPDATE candidate_reply_queue
            SET lease_expires_at = ? WHERE reply_id = ?
            """,
            (expired, reply_id),
        )

    recovered = CandidateAutomationStore(database).get_reply(reply_id)

    assert recovered is not None
    assert recovered["status"] == "manual_review"
    assert "outcome_unknown" in str(recovered["reason"])


def test_bridged_reply_requires_exact_current_authorization_before_claim(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    store.record_inbox_snapshot(
        _snapshot(
            "请介绍一下最相关的项目。",
            message_id="bridge_authorization_message",
            observed_at="2026-08-10T04:00:00+00:00",
        )
    )
    conversation_id = str(store.list_conversations()[0]["conversation_id"])
    assert store.bind_conversation_opportunity(conversation_id, "job_a") is True
    pending = store.list_reply_queue()[0]
    content_fingerprint = "c" * 64
    bridged = store.bridge_approved_communication_reply(
        queue_intent_id="queue_intent_authorized",
        communication_draft_id="communication_draft_authorized",
        communication_version_id="communication_version_authorized",
        approved_content_fingerprint=content_fingerprint,
        conversation_id=conversation_id,
        trigger_message_fingerprint=str(pending["trigger_message_fingerprint"]),
        opportunity_id="job_a",
        reply_text="第一段回应。\n\n第二段项目证据。",
    )

    assert bridged["status"] == "awaiting_external_authorization"
    assert bridged["reply_text"] == "第一段回应。\n\n第二段项目证据。"
    assert store.claim_next_reply() is None
    with pytest.raises(ValueError, match="精确授权"):
        store.update_reply(
            str(bridged["reply_id"]),
            status="ready_for_automation",
            risk_level="low",
            reason="不得绕过桥接授权",
            reply_text=str(bridged["reply_text"]),
            opportunity_id="job_a",
        )
    with pytest.raises(ValueError, match="正文指纹"):
        store.authorize_bridged_reply(
            reply_id=str(bridged["reply_id"]),
            queue_intent_id="queue_intent_authorized",
            expected_content_fingerprint="d" * 64,
        )
    authorized = store.authorize_bridged_reply(
        reply_id=str(bridged["reply_id"]),
        queue_intent_id="queue_intent_authorized",
        expected_content_fingerprint=content_fingerprint,
    )
    assert authorized["status"] == "ready_for_automation"
    claimed = store.claim_next_reply()
    assert claimed is not None
    assert claimed[0]["reply_id"] == bridged["reply_id"]


def test_subsystem_failures_back_off_and_success_resets_health(tmp_path) -> None:
    store = _store(tmp_path)

    first = store.record_subsystem_failure(
        "boss_inbox_project_browser",
        "login required",
        manual_action_required=True,
    )

    assert first["status"] == "manual_action_required"
    assert first["consecutiveFailures"] == 1
    assert first["nextAttemptAt"]
    assert store.subsystem_ready("boss_inbox_project_browser") is False

    healthy = store.record_subsystem_success("boss_inbox_project_browser")

    assert healthy["status"] == "healthy"
    assert healthy["consecutiveFailures"] == 0
    assert healthy["nextAttemptAt"] == ""


def test_platform_schedule_survives_restart_and_supports_cycle_cooldown(
    tmp_path,
) -> None:
    database = tmp_path / "candidate_automation.sqlite3"
    store = CandidateAutomationStore(database)

    assert store.subsystem_schedule(
        "boss_job_discovery",
        minimum_interval_seconds=1800,
        jitter_seconds=300,
    )["due"] is True

    store.record_subsystem_success(
        "boss_job_discovery",
        next_attempt_after_seconds=12 * 60 * 60,
    )
    restarted = CandidateAutomationStore(database)
    schedule = restarted.subsystem_schedule(
        "boss_job_discovery",
        minimum_interval_seconds=1800,
        jitter_seconds=300,
    )

    assert schedule["due"] is False
    assert schedule["reason"] == "scheduled"
    assert schedule["nextAttemptAt"]
    assert store.subsystem_ready("boss_inbox_project_browser") is True


def test_subsystem_health_can_be_reset_after_operator_fix(tmp_path) -> None:
    store = _store(tmp_path)
    store.record_subsystem_failure(
        "boss_job_discovery",
        "login required",
        manual_action_required=True,
    )

    health = store.reset_subsystem_health("boss_job_discovery")

    assert health["boss_job_discovery"]["status"] == "ready"
    assert health["boss_job_discovery"]["consecutiveFailures"] == 0
    assert health["boss_job_discovery"]["nextAttemptAt"] == ""
    assert store.subsystem_ready("boss_job_discovery") is True


def test_manual_action_required_never_reopens_only_because_timer_elapsed(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    store.record_subsystem_failure(
        "boss_platform_active_browser",
        "security verification required",
        manual_action_required=True,
        retry_after_seconds=30,
    )
    expired = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    with sqlite3.connect(store.database_path) as connection:
        connection.execute(
            "UPDATE candidate_automation_subsystems SET next_attempt_at = ? "
            "WHERE subsystem_name = ?",
            (expired, "boss_platform_active_browser"),
        )

    assert store.subsystem_ready("boss_platform_active_browser") is False
    schedule = store.subsystem_schedule(
        "boss_platform_active_browser",
        minimum_interval_seconds=300,
    )
    assert schedule["due"] is False
    assert schedule["reason"] == "manual_action_required"


def test_maintenance_is_preview_only_until_explicit_apply_and_preserves_review(
    tmp_path,
) -> None:
    database = tmp_path / "candidate_automation.sqlite3"
    store = CandidateAutomationStore(database)
    completed, _ = store.enqueue(
        opportunity_id="job_old",
        campaign_id="campaign_old",
        dedupe_key="d" * 64,
        priority=70,
    )
    claimed, token = store.claim_next()
    store.finish_claim(
        claimed.work_item_id,
        token,
        status="completed",
        outcome="old completed",
    )
    review, _ = store.enqueue(
        opportunity_id="job_review",
        campaign_id="campaign_review",
        dedupe_key="e" * 64,
        priority=60,
    )
    review_claimed, review_token = store.claim_next()
    store.finish_claim(
        review_claimed.work_item_id,
        review_token,
        status="manual_review",
        outcome="preserve me",
    )
    old = (
        datetime.now(timezone.utc) - timedelta(days=400)
    ).isoformat()
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            UPDATE candidate_automation_work_items
            SET updated_at = ?
            WHERE work_item_id IN (?, ?)
            """,
            (old, completed.work_item_id, review.work_item_id),
        )

    preview = store.maintenance(retention_days=180)
    assert preview["mode"] == "preview"
    assert preview["eligible"]["workItems"] == 1
    assert len(store.list_work_items()) == 2

    applied = store.maintenance(retention_days=180, apply=True)
    remaining = store.list_work_items()

    assert applied["deleted"]["workItems"] == 1
    assert [item["status"] for item in remaining] == ["manual_review"]


def test_business_idempotency_is_campaign_independent_and_blocks_reconciliation(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    first_key = store.work_dedupe_key(
        platform="boss_jobs_candidate",
        account_scope="project_browser_profile:boss_jobs",
        stable_target="boss_job_123",
        action_kind="application",
        target_fingerprint="f" * 64,
        source_fingerprint="1" * 64,
        campaign_id="campaign_a",
        profile_fingerprint="a" * 64,
    )
    second_key = store.work_dedupe_key(
        platform="boss_jobs_candidate",
        account_scope="project_browser_profile:boss_jobs",
        stable_target="boss_job_123",
        action_kind="application",
        target_fingerprint="e" * 64,
        source_fingerprint="2" * 64,
        campaign_id="campaign_b",
        profile_fingerprint="b" * 64,
    )
    assert first_key == second_key

    first, created = store.enqueue(
        opportunity_id="job_a",
        campaign_id="campaign_a",
        dedupe_key=first_key,
        business_key=first_key,
        priority=80,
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
    duplicate, duplicate_created = store.enqueue(
        opportunity_id="job_a",
        campaign_id="campaign_b",
        dedupe_key=second_key,
        business_key=second_key,
        priority=90,
    )

    assert created is True
    assert pending.status == "reconciliation_pending"
    assert duplicate_created is False
    assert duplicate.work_item_id == first.work_item_id
    resolved = store.resolve_work_reconciliation(
        first.work_item_id,
        outcome="career_writeback_completed",
    )
    assert resolved.status == "completed"


def test_hr_success_remains_persistent_until_reconciliation_finishes(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    store.record_inbox_snapshot(
        _snapshot(
            "您好，有兴趣了解吗",
            message_id="reply_reconciliation_message",
            observed_at="2026-07-26T04:00:00+00:00",
        )
    )
    reply = store.list_reply_queue()[0]
    assert len(str(reply["business_key"])) == 64
    reply_id = str(reply["reply_id"])
    store.update_reply(
        reply_id,
        status="ready_for_automation",
        risk_level="low",
        reason="低风险",
        reply_text="您好，我有兴趣。",
        opportunity_id="job_a",
    )
    claimed, token = store.claim_next_reply()
    pending = store.finish_reply_claim(
        str(claimed["reply_id"]),
        token,
        status="reconciliation_pending",
        reason="platform_confirmed_success",
    )

    assert pending["status"] == "reconciliation_pending"
    assert store.claim_next_reply() is None
    resolved = store.resolve_reply_reconciliation(
        reply_id,
        reason="career_writeback_completed",
    )
    assert resolved["status"] == "sent"
    assert resolved["sent_at"]


def test_maintenance_preserves_external_outcome_idempotency_ledger(tmp_path) -> None:
    database = tmp_path / "candidate_automation.sqlite3"
    store = CandidateAutomationStore(database)
    key = store.work_dedupe_key(
        platform="boss_jobs_candidate",
        account_scope="project_browser_profile:boss_jobs",
        stable_target="retained_external_job",
        action_kind="application",
        target_fingerprint="f" * 64,
    )
    item, _ = store.enqueue(
        opportunity_id="job_retained",
        campaign_id="campaign_a",
        dedupe_key=key,
        business_key=key,
        priority=70,
    )
    claimed, token = store.claim_next()
    store.update_claim(
        claimed.work_item_id,
        token,
        stage="external_execution",
        external_started=True,
    )
    store.finish_claim(
        claimed.work_item_id,
        token,
        status="completed",
        outcome="platform_confirmed_success",
    )
    old = (datetime.now(timezone.utc) - timedelta(days=400)).isoformat()
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            UPDATE candidate_automation_work_items
            SET updated_at = ? WHERE work_item_id = ?
            """,
            (old, item.work_item_id),
        )

    result = store.maintenance(retention_days=180, apply=True)

    assert result["externalOutcomeLedgerPreserved"] is True
    assert store.list_work_items()[0]["work_item_id"] == item.work_item_id


def test_legacy_external_outcome_without_business_key_still_blocks_duplicate(
    tmp_path,
) -> None:
    database = tmp_path / "candidate_automation.sqlite3"
    store = CandidateAutomationStore(database)
    legacy, _ = store.enqueue(
        opportunity_id="job_legacy",
        campaign_id="campaign_old",
        dedupe_key="d" * 64,
        priority=70,
    )
    claimed, token = store.claim_next()
    store.update_claim(
        claimed.work_item_id,
        token,
        stage="external_execution",
        external_started=True,
    )
    store.finish_claim(
        claimed.work_item_id,
        token,
        status="completed",
        outcome="legacy_platform_success",
    )
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            UPDATE candidate_automation_work_items
            SET business_key = '' WHERE work_item_id = ?
            """,
            (legacy.work_item_id,),
        )
    new_key = store.work_dedupe_key(
        platform="boss_jobs_candidate",
        account_scope="project_browser_profile:boss_jobs",
        stable_target="legacy_target",
        action_kind="application",
        target_fingerprint="f" * 64,
    )

    existing, created = store.enqueue(
        opportunity_id="job_legacy",
        campaign_id="campaign_new",
        dedupe_key=new_key,
        business_key=new_key,
        priority=90,
    )

    assert created is False
    assert existing.work_item_id == legacy.work_item_id


def test_freeze_for_optimization_atomically_disables_runtime_and_leases(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    settings = store.load_settings()
    settings.update(
        {
            "executionEnabled": True,
            "hrReplyExecutionEnabled": True,
            "groundedProfessionalRepliesEnabled": True,
        }
    )
    store.save_settings(settings)
    store.set_runtime_state(enabled=True, paused=False)
    assert store.acquire_owner("active_owner") is True
    store.enqueue(
        opportunity_id="job_freeze",
        campaign_id="campaign_freeze",
        dedupe_key="c" * 64,
        priority=100,
    )
    claimed, _token = store.claim_next()

    result = store.freeze_for_optimization()
    frozen_settings = store.load_settings()

    assert result["verifiedFrozen"] is True
    assert result["ownerLeaseActive"] is False
    assert result["activeWorkClaims"] == 0
    assert result["workClaimsReleased"] == 1
    assert store.list_work_items()[0]["status"] == "pending"
    assert frozen_settings["executionEnabled"] is False
    assert frozen_settings["hrReplyExecutionEnabled"] is False
    assert frozen_settings["groundedProfessionalRepliesEnabled"] is False
    assert store.heartbeat_owner("active_owner") is False
    assert claimed.work_item_id == store.list_work_items()[0]["work_item_id"]


def test_review_required_application_cannot_be_claimed_before_human_approval(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    item, created = store.enqueue(
        opportunity_id="job_review_gate",
        campaign_id="campaign_review_gate",
        dedupe_key="d" * 64,
        priority=100,
        initial_status="awaiting_human_approval",
    )

    assert created is True
    assert item.status == "awaiting_human_approval"
    assert store.claim_next() is None

    approved = store.approve_work_item(item.work_item_id)
    claimed = store.claim_next()

    assert approved.status == "pending"
    assert approved.stage == "human_approved"
    assert claimed is not None
    assert claimed[0].work_item_id == item.work_item_id


def test_research_package_repair_requeues_only_pre_external_local_failure(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    item, _created = store.enqueue(
        opportunity_id="job_research_repair",
        campaign_id="campaign_research_repair",
        dedupe_key="e" * 64,
        priority=100,
    )
    claimed, token = store.claim_next()
    assert claimed.work_item_id == item.work_item_id
    store.finish_claim(
        item.work_item_id,
        token,
        status="manual_review",
        outcome=(
            "逐公司研究包尚未通过质量门：需要当前精确JD、公司主来源、"
            "未来工作对象、源码证据映射和分段首聊；未启动外部写入"
        ),
    )

    repaired = store.retry_after_research_package_repair(
        item.work_item_id,
        evidence_ref="outputs/company-package.json",
        campaign_id="campaign_repaired",
    )

    assert repaired.status == "pending"
    assert repaired.stage == "evaluate"
    assert repaired.outcome == ""
    assert repaired.campaign_id == "campaign_repaired"
    assert store.claim_next()[0].work_item_id == item.work_item_id


def test_research_package_repair_refuses_unknown_external_outcome(tmp_path) -> None:
    store = _store(tmp_path)
    item, _created = store.enqueue(
        opportunity_id="job_unknown_external",
        campaign_id="campaign_unknown_external",
        dedupe_key="f" * 64,
        priority=100,
    )
    claimed, token = store.claim_next()
    assert claimed.work_item_id == item.work_item_id
    store.update_claim(
        item.work_item_id,
        token,
        stage="external_execution",
        external_started=True,
    )
    store.finish_claim(
        item.work_item_id,
        token,
        status="manual_review",
        outcome="外部执行启动后发生异常，禁止自动重试",
    )

    with pytest.raises(ValueError, match="不能安全重试|外部执行已开始"):
        store.retry_after_research_package_repair(
            item.work_item_id,
            evidence_ref="outputs/company-package.json",
        )


def test_pre_external_terminal_item_can_bind_a_fresh_bounded_campaign(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    item, _created = store.enqueue(
        opportunity_id="job_campaign_refresh",
        campaign_id="campaign_old",
        dedupe_key="2" * 64,
        priority=100,
    )
    claimed, token = store.claim_next()
    terminal_outcome = "authorization expired before external execution"
    store.finish_claim(
        item.work_item_id,
        token,
        status="skipped",
        outcome=terminal_outcome,
    )

    repaired = store.retry_pre_external_terminal_item(
        item.work_item_id,
        expected_outcome=terminal_outcome,
        campaign_id="campaign_new_bounded",
        evidence_ref="explicit-test-authorization",
    )

    assert repaired.status == "pending"
    assert repaired.stage == "evaluate"
    assert repaired.campaign_id == "campaign_new_bounded"
    assert repaired.outcome == ""


def test_pre_external_terminal_retry_refuses_started_execution(tmp_path) -> None:
    store = _store(tmp_path)
    item, _created = store.enqueue(
        opportunity_id="job_started_campaign_refresh",
        campaign_id="campaign_old",
        dedupe_key="3" * 64,
        priority=100,
    )
    claimed, token = store.claim_next()
    store.update_claim(
        item.work_item_id,
        token,
        stage="external_execution",
        external_started=True,
    )
    terminal_outcome = "external result unknown"
    store.finish_claim(
        item.work_item_id,
        token,
        status="manual_review",
        outcome=terminal_outcome,
    )

    with pytest.raises(ValueError, match="pre-external terminal decision"):
        store.retry_pre_external_terminal_item(
            item.work_item_id,
            expected_outcome=terminal_outcome,
            campaign_id="campaign_new_bounded",
            evidence_ref="explicit-test-authorization",
        )


def test_pre_external_terminal_retry_can_extend_only_local_attempt_budget(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    item, _created = store.enqueue(
        opportunity_id="job_local_budget",
        campaign_id="campaign_old",
        dedupe_key="4" * 64,
        priority=100,
        max_attempts=1,
    )
    claimed, token = store.claim_next()
    terminal_outcome = "local package became stale before execution"
    store.finish_claim(
        item.work_item_id,
        token,
        status="manual_review",
        outcome=terminal_outcome,
    )

    with pytest.raises(ValueError, match="pre-external terminal decision"):
        store.retry_pre_external_terminal_item(
            item.work_item_id,
            expected_outcome=terminal_outcome,
            campaign_id="campaign_new_bounded",
            evidence_ref="explicit-test-authorization",
        )

    repaired = store.retry_pre_external_terminal_item(
        item.work_item_id,
        expected_outcome=terminal_outcome,
        campaign_id="campaign_new_bounded",
        evidence_ref="explicit-test-authorization",
        extend_attempt_budget=True,
    )

    assert repaired.status == "pending"
    assert repaired.attempt_count == 1
    assert repaired.max_attempts == 2
