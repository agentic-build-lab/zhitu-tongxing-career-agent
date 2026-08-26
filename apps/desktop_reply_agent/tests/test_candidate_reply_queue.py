from __future__ import annotations

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_reply_queue import CandidateReplyQueueService
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity
from desktop_reply_agent.career_store import CareerRepository


def _prepare(
    tmp_path,
    professional_reply_drafter=None,
    resume_attachment_preparer=None,
    interview_reply_decider=None,
    *,
    allow_grounded_professional_automation=False,
):
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.upsert_opportunity(
        JobOpportunity(
            "job_a",
            company_name="甲公司",
            job_title="AI工程师",
            source_url="https://www.zhipin.com/job_detail/a.html",
        )
    )
    store = CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3")
    service = CandidateReplyQueueService(
        repository,
        store,
        professional_reply_drafter=professional_reply_drafter,
        resume_attachment_preparer=resume_attachment_preparer,
        interview_reply_decider=interview_reply_decider,
        allow_grounded_professional_automation=(
            allow_grounded_professional_automation
        ),
    )
    return store, service


def _inbound(text: str, message_id: str) -> dict:
    return {
        "observedAt": f"2026-07-26T0{message_id[-1]}:00:00+00:00",
        "conversations": [
            {
                "conversationId": f"conversation_{message_id}",
                "recruiterName": "王女士",
                "companyName": "甲公司",
                "jobTitle": "AI工程师",
                "unreadCount": 1,
                "lastMessage": {
                    "direction": "recruiter",
                    "text": text,
                    "externalMessageId": message_id,
                    "timeText": "刚刚",
                },
            }
        ],
    }


def test_low_risk_greeting_gets_factual_draft(tmp_path) -> None:
    store, service = _prepare(tmp_path)
    store.record_inbox_snapshot(_inbound("您好，这个岗位有兴趣了解吗", "message_1"))

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["prepared"] == 1
    assert item["status"] == "ready_for_automation"
    assert item["opportunity_id"] == "job_a"
    assert item["reply_text"] == "您好，可以的，我对这个岗位有兴趣。您直接说就行。"


def test_resume_or_email_request_never_uses_plain_text_auto_reply(tmp_path) -> None:
    store, service = _prepare(tmp_path)
    store.record_inbox_snapshot(
        _inbound("方便把简历发到我的邮箱吗", "message_9")
    )

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["needsUser"] == 1
    assert item["status"] == "needs_user"
    assert item["reply_text"] == ""


def test_resume_request_enters_automation_only_with_bound_attachment(tmp_path) -> None:
    class PreparedAttachment:
        def prepare_reply_attachment(self, **kwargs):  # type: ignore[no-untyped-def]
            assert kwargs["opportunity_id"] == "job_a"
            assert kwargs["platform_id"] == "boss_jobs_candidate"
            return {
                "ready": True,
                "attachment": {
                    "available": True,
                    "displayName": "简历（甲公司-AI工程师）.pdf",
                    "sha256": "a" * 64,
                },
                "capacityPlan": {"action": "upload"},
            }

    store, service = _prepare(
        tmp_path,
        resume_attachment_preparer=PreparedAttachment(),
    )
    store.record_inbox_snapshot(_inbound("方便发一份简历吗", "message_9"))

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["prepared"] == 1
    assert result["needsUser"] == 0
    assert item["status"] == "ready_for_automation"
    assert item["reply_text"] == "您好，可以的，我把简历发您。"


def test_salary_schedule_and_sensitive_questions_never_auto_reply(tmp_path) -> None:
    store, service = _prepare(tmp_path)
    store.record_inbox_snapshot(_inbound("你的期望薪资是多少", "message_2"))
    store.record_inbox_snapshot(_inbound("请提供身份证号", "message_3"))

    result = service.prepare_pending()
    statuses = {item["status"] for item in store.list_reply_queue()}

    assert result["needsUser"] == 1
    assert result["blocked"] == 1
    assert statuses == {"needs_user", "blocked"}


def test_confirmed_salary_and_contact_values_auto_reply_without_second_approval(
    tmp_path,
) -> None:
    store, service = _prepare(tmp_path)
    service.repository.save_profile(
        CandidateProfile(
            display_name="测试候选人",
            email="candidate@example.com",
            phone="13812345678",
            salary_target_min_k=20,
            salary_target_max_k=26,
            target_roles=["AI工程师"],
        )
    )
    store.record_inbox_snapshot(_inbound("你的期望薪资是多少", "message_2"))
    store.record_inbox_snapshot(_inbound("方便给一下邮箱吗", "message_3"))

    result = service.prepare_pending()
    items = {item["trigger_message_text"]: item for item in store.list_reply_queue()}

    assert result["prepared"] == 2
    assert result["needsUser"] == 0
    assert items["你的期望薪资是多少"]["status"] == "ready_for_automation"
    assert "20–26K" in items["你的期望薪资是多少"]["reply_text"]
    assert items["方便给一下邮箱吗"]["status"] == "ready_for_automation"
    assert "candidate@example.com" in items["方便给一下邮箱吗"]["reply_text"]


def test_interview_time_still_requires_policy_decision(tmp_path) -> None:
    store, service = _prepare(tmp_path)
    store.record_inbox_snapshot(
        _inbound("明天下午两点方便面试吗", "message_2")
    )

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["needsUser"] == 1
    assert item["status"] == "needs_user"
    assert "可用时间策略" in item["reason"]


def test_interview_time_enters_queue_when_saved_policy_decider_covers_it(
    tmp_path,
) -> None:
    class CoveredInterview:
        def prepare_schedule_reply(self, **kwargs):  # type: ignore[no-untyped-def]
            assert kwargs["opportunity_id"] == "job_a"
            return {
                "ready": True,
                "replyText": "好的，8月17日下午2点可以，我会准时参加线上面试。",
            }

    store, service = _prepare(
        tmp_path,
        interview_reply_decider=CoveredInterview(),
    )
    store.record_inbox_snapshot(
        _inbound("8月17日下午两点线上面试方便吗", "message_2")
    )

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["prepared"] == 1
    assert item["status"] == "ready_for_automation"
    assert item["reply_text"].startswith("好的，8月17日")


def test_confirmed_profile_fact_question_gets_bounded_factual_reply(tmp_path) -> None:
    store, service = _prepare(tmp_path)
    service.repository.save_profile(
        CandidateProfile(
            display_name="测试候选人",
            education="硕士",
            major="自动化",
            skills=["Python", "PyTorch"],
            projects="机器人智能体项目",
            target_roles=["AI工程师"],
        )
    )
    store.record_inbox_snapshot(
        _inbound("你的学历和技术栈是什么？做过什么项目？", "message_4")
    )

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["prepared"] == 1
    assert item["status"] == "ready_for_automation"
    assert "硕士" in item["reply_text"]
    assert "Python、PyTorch" in item["reply_text"]
    assert "机器人智能体项目" in item["reply_text"]
    assert "电话" not in item["reply_text"]
    assert "已确认的候选人资料" not in item["reply_text"]


def test_shared_customer_service_risk_policy_catches_link_in_profile_fact(
    tmp_path,
) -> None:
    store, service = _prepare(tmp_path)
    service.repository.save_profile(
        CandidateProfile(
            display_name="测试候选人",
            projects="项目说明见 https://example.com/demo",
            target_roles=["AI工程师"],
        )
    )
    store.record_inbox_snapshot(
        _inbound("可以介绍一下你的项目吗", "message_5")
    )

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["needsUser"] == 1
    assert item["status"] == "needs_user"
    assert "共享回复策略" in item["reason"]


def test_deep_technical_question_is_not_reduced_to_skill_list(tmp_path) -> None:
    store, service = _prepare(tmp_path)
    service.repository.save_profile(
        CandidateProfile(
            display_name="测试候选人",
            skills=["Python", "PyTorch"],
            target_roles=["AI工程师"],
        )
    )
    store.record_inbox_snapshot(
        _inbound("请详细说明你如何排查 PyTorch 训练 OOM？", "message_6")
    )

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["needsUser"] == 1
    assert item["status"] == "needs_user"
    assert "深度技术" in item["reason"]
    assert item["reply_text"] == ""


def test_deep_technical_question_gets_review_gated_professional_draft(
    tmp_path,
) -> None:
    class FakeDrafter:
        def draft(self, **kwargs):
            assert kwargs["opportunity_id"] == "job_a"
            return {
                "canAnswer": True,
                "replyText": (
                    "我处理过训练显存问题，会先按算子和批次定位峰值，"
                    "再结合贵司训练链路选择梯度累积或检查点方案。"
                ),
                "missingFacts": [],
            }

    store, service = _prepare(
        tmp_path,
        professional_reply_drafter=FakeDrafter(),
    )
    store.record_inbox_snapshot(
        _inbound("请详细说明你如何排查训练OOM？", "message_9")
    )

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["needsUser"] == 1
    assert result["prepared"] == 0
    assert item["status"] == "needs_user"
    assert item["risk_level"] == "medium"
    assert "专业回复草稿" in item["reason"]
    assert "显存问题" in item["reply_text"]


def test_grounded_professional_reply_can_enter_all_day_queue(tmp_path) -> None:
    class GroundedDrafter:
        def draft(self, **kwargs):
            return {
                "canAnswer": True,
                "replyText": (
                    "我在已完成的智能体项目中处理过检索质量问题。"
                    "结合贵司企业知识场景，我会先建立可回放评测集，"
                    "再按召回、重排和回答忠实度分层定位。"
                ),
                "usedClaimIds": ["claim:project_agent"],
                "usedResearchEvidenceIds": ["research:company_product"],
                "missingFacts": [],
                "reviewReasons": [],
                "requiresUserReview": False,
            }

    store, service = _prepare(
        tmp_path,
        professional_reply_drafter=GroundedDrafter(),
        allow_grounded_professional_automation=True,
    )
    store.record_inbox_snapshot(
        _inbound("请详细说明你如何排查RAG检索质量？", "message_0")
    )

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["prepared"] == 1
    assert result["needsUser"] == 0
    assert item["status"] == "ready_for_automation"
    assert item["risk_level"] == "low"
    assert "企业证据引用" in item["reason"]


def test_unknown_named_skill_does_not_reply_with_unrelated_skill_list(
    tmp_path,
) -> None:
    store, service = _prepare(tmp_path)
    service.repository.save_profile(
        CandidateProfile(
            display_name="测试候选人",
            skills=["Python", "PyTorch"],
            target_roles=["AI工程师"],
        )
    )
    store.record_inbox_snapshot(
        _inbound("你熟悉 Kubernetes 吗？", "message_7")
    )

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["needsUser"] == 1
    assert item["status"] == "needs_user"
    assert "没有已确认答案" in item["reason"]


def test_known_named_skill_gets_narrow_factual_confirmation(tmp_path) -> None:
    store, service = _prepare(tmp_path)
    service.repository.save_profile(
        CandidateProfile(
            display_name="测试候选人",
            skills=["Python", "PyTorch", "SQLite"],
            target_roles=["AI工程师"],
        )
    )
    store.record_inbox_snapshot(_inbound("你熟悉 PyTorch 吗？", "message_8"))

    result = service.prepare_pending()
    item = store.list_reply_queue()[0]

    assert result["prepared"] == 1
    assert "我使用过PyTorch" in item["reply_text"]
    assert "Python" not in item["reply_text"]
    assert "SQLite" not in item["reply_text"]
