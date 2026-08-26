from __future__ import annotations

from datetime import datetime, timezone

from desktop_reply_agent.job_listing_status import (
    ACTIVE_PUBLIC,
    EXPIRED,
    NEEDS_LOGIN_VERIFICATION,
    evaluate_job_listing_status,
)


def test_visible_expired_banner_overrides_active_status_and_action_button() -> None:
    decision = evaluate_job_listing_status(
        source="智联招聘",
        url="https://www.zhaopin.com/jobdetail/example.htm",
        visible_status_text="该职位已失效，看看其他机会吧 立即沟通",
        semantic_text="15-20K 经验不限 招3人 完整岗位职责",
        explicit_status=ACTIVE_PUBLIC,
    )

    assert decision.status == EXPIRED
    assert decision.terminal is True
    assert decision.recommendation_eligible is False
    assert decision.evidence_kind == "visible_status_text"


def test_zhaopin_main_position_status_four_is_expired_without_dom_banner() -> None:
    html = """
    <html><body><button>立即沟通</button><script>
    __INITIAL_STATE__={"jobDetail":{"detailedCompany":{"status":"PASS"},
    "detailedPosition":{"positionName":"AI智能体运营师",
    "positionStatus":4,"jobStatus":4,"recruitNumber":3}}};
    </script></body></html>
    """

    decision = evaluate_job_listing_status(
        source="智联招聘",
        url="https://www.zhaopin.com/jobdetail/CC329331810J40892940603.htm",
        page_html=html,
        explicit_status=ACTIVE_PUBLIC,
    )

    assert decision.status == EXPIRED
    assert decision.evidence_kind == "platform_internal_state"
    assert "positionStatus=4" in decision.platform_status


def test_expired_valid_through_overrides_retained_job_posting() -> None:
    decision = evaluate_job_listing_status(
        source="企业招聘官网",
        url="https://careers.example/jobs/1",
        raw_metadata={"valid_through": "2026-08-01"},
        explicit_status=ACTIVE_PUBLIC,
        now=datetime(2026, 8, 5, tzinfo=timezone.utc),
    )

    assert decision.status == EXPIRED
    assert decision.evidence_kind == "structured_valid_through"


def test_security_page_is_verification_required_not_active_or_expired() -> None:
    decision = evaluate_job_listing_status(
        source="BOSS直聘",
        url="https://www.zhipin.com/web/geek/jobs",
        visible_status_text="请完成安全验证后继续访问",
        explicit_status=ACTIVE_PUBLIC,
    )

    assert decision.status == NEEDS_LOGIN_VERIFICATION
    assert decision.terminal is False
    assert decision.recommendation_eligible is False


def test_inactive_copy_inside_script_bundle_does_not_false_expire_active_job() -> None:
    decision = evaluate_job_listing_status(
        source="招聘官网",
        url="https://careers.example/jobs/active",
        visible_status_text="AI工程师 负责Agent开发",
        page_html=(
            "<script>const translations={expired:'该职位已失效'};</script>"
            "<main>AI工程师 负责Agent开发</main>"
        ),
        explicit_status=ACTIVE_PUBLIC,
    )

    assert decision.status == ACTIVE_PUBLIC
    assert decision.recommendation_eligible is True
