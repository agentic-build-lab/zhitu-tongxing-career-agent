from __future__ import annotations

from dataclasses import replace
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

import pytest
from candidate_platform_plugins import (
    BOSS_OWNER_VERIFIED_CONFIRMATION,
    BOSS_REOPEN_CONFIRMATION,
    PlatformExecutionApprovalStore,
)

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.boss_platform_access import BossPlatformAccessController
from desktop_reply_agent.parallel_job_automation_cli import (
    _arm_boss,
    _boss_snapshot,
    _combined_status,
    _disarm_boss,
)
from desktop_reply_agent.zhilian_auto_apply_cli import (
    _arm_zhilian,
    _bounded_batch_config,
    _control_blockers,
    _disarm_zhilian,
    _storage_paths,
    build_parser,
)
from desktop_reply_agent.zhilian_auto_apply import (
    ZHILIAN_PART_TIME_PLATFORM_ID,
    ZHILIAN_PLATFORM_ID,
    ZhilianApplyLedger,
    ZhilianAutoApplyConfig,
    ZhilianAutoApplyRunner,
    ZhilianControlStore,
    ZhilianJob,
    ZhilianSafetyStop,
    evaluate_job,
    extract_detail_header_facts,
    plan_attachment_resume_selection,
    salary_monthly_bounds,
    search_url_for_city,
    validate_default_attachment_resume,
    zhilian_account_scope,
)


def _config(tmp_path: Path, **overrides: object) -> ZhilianAutoApplyConfig:
    resume = tmp_path / "简历（1）.pdf"
    resume.write_bytes(b"%PDF-1.4\n% test resume\n")
    config = ZhilianAutoApplyConfig(
        keywords=("AI Agent",),
        resume_path=str(resume),
        resume_sha256=sha256(resume.read_bytes()).hexdigest(),
        **overrides,
    )
    config.validate()
    return config


def _job(
    *,
    salary: str = "15-25K",
    updated: str = "今天更新",
    location: str = "北京",
    body: str = "负责AI Agent、RAG知识库和Python FastAPI工程开发",
) -> ZhilianJob:
    return ZhilianJob(
        job_id="job_100001",
        url="https://www.zhaopin.com/jobdetail/job_100001.htm",
        title="AI Agent开发工程师",
        company="测试科技有限公司",
        salary_text=salary,
        location_text=location,
        updated_text=updated,
        body_text=body,
        discovered_keyword="AI Agent",
    )


def _ready_boss(access: BossPlatformAccessController) -> None:
    access.mark_owner_verified(
        confirmation=BOSS_OWNER_VERIFIED_CONFIRMATION,
        note="test owner check",
    )
    access.reopen_system_gate(
        confirmation=BOSS_REOPEN_CONFIRMATION,
        note="test reopen",
    )


def test_cli_accepts_isolated_part_time_login_command() -> None:
    args = build_parser().parse_args(["login-part-time"])

    assert args.command == "login-part-time"
    assert args.url == "https://www.zhaopin.com/"
    assert args.profile_id == ZHILIAN_PART_TIME_PLATFORM_ID


class _SecurityLocator:
    def __init__(self, visible: bool = False) -> None:
        self._visible = visible

    def count(self) -> int:
        return 1 if self._visible else 0

    def nth(self, _index: int) -> "_SecurityLocator":
        return self

    def is_visible(self) -> bool:
        return self._visible


class _SecurityPage:
    def __init__(self, *, url: str, visible_selector: str = "") -> None:
        self.url = url
        self._visible_selector = visible_selector

    def locator(self, selector: str) -> _SecurityLocator:
        return _SecurityLocator(selector == self._visible_selector)


def test_security_check_ignores_an_isolated_captcha_word() -> None:
    page = _SecurityPage(url="https://www.zhaopin.com/sou/jl530/kw01/p1")

    ZhilianAutoApplyRunner._assert_safe_page(
        page,
        "账号已登录，可在安全设置中使用短信验证码修改手机号",
    )


def test_security_check_stops_for_explicit_verification_prompt() -> None:
    page = _SecurityPage(url="https://www.zhaopin.com/sou/jl530/kw01/p1")

    with pytest.raises(ZhilianSafetyStop) as blocked:
        ZhilianAutoApplyRunner._assert_safe_page(page, "请输入验证码后继续访问")

    assert blocked.value.reason_code == "verification_or_risk"


def test_security_check_stops_for_visible_captcha_control() -> None:
    selector = "input[placeholder*='验证码']"
    page = _SecurityPage(
        url="https://www.zhaopin.com/sou/jl530/kw01/p1",
        visible_selector=selector,
    )

    with pytest.raises(ZhilianSafetyStop) as blocked:
        ZhilianAutoApplyRunner._assert_safe_page(page, "请继续")

    assert blocked.value.reason_code == "verification_or_risk"


def test_cli_supports_a_small_explicit_dry_run_batch(tmp_path: Path) -> None:
    args = build_parser().parse_args(
        [
            "dry-run",
            "--keyword",
            "AI开发兼职",
            "--maximum-results",
            "8",
            "--maximum-scroll-rounds",
            "1",
            "--maximum-applications",
            "3",
        ]
    )

    bounded = _bounded_batch_config(_config(tmp_path), args)

    assert bounded.keywords == ("AI开发兼职",)
    assert bounded.maximum_results_per_keyword == 8
    assert bounded.maximum_scroll_rounds == 1
    assert bounded.maximum_applications == 3


def test_cli_supports_the_same_small_batch_when_arming(tmp_path: Path) -> None:
    args = build_parser().parse_args(
        [
            "arm",
            "--confirm",
            "I_AUTHORIZE_ZHILIAN_APPLICATION_ONLY",
            "--keyword",
            "software development part time",
            "--maximum-results",
            "8",
            "--maximum-scroll-rounds",
            "1",
            "--maximum-applications",
            "3",
        ]
    )

    bounded = _bounded_batch_config(_config(tmp_path), args)

    assert bounded.keywords == ("software development part time",)
    assert bounded.maximum_results_per_keyword == 8
    assert bounded.maximum_scroll_rounds == 1
    assert bounded.maximum_applications == 3


def test_full_time_and_part_time_use_separate_storage_paths(tmp_path: Path) -> None:
    full_ledger, full_approvals = _storage_paths(tmp_path, ZHILIAN_PLATFORM_ID)
    part_ledger, part_approvals = _storage_paths(
        tmp_path, ZHILIAN_PART_TIME_PLATFORM_ID
    )

    assert full_ledger.name == "zhilian_auto_apply.sqlite3"
    assert full_approvals.name == "zhilian_execution_approvals.sqlite3"
    assert part_ledger.name == "zhilian_auto_apply_part_time.sqlite3"
    assert part_approvals.name == "zhilian_execution_approvals_part_time.sqlite3"
    assert {full_ledger, full_approvals}.isdisjoint(
        {part_ledger, part_approvals}
    )


def test_part_time_profile_changes_config_and_account_fingerprints(
    tmp_path: Path,
) -> None:
    full_config = _config(tmp_path)
    part_config = replace(
        full_config,
        profile_id=ZHILIAN_PART_TIME_PLATFORM_ID,
    )
    part_config.validate()

    assert full_config.fingerprint() != part_config.fingerprint()
    assert zhilian_account_scope(full_config.profile_id) != zhilian_account_scope(
        part_config.profile_id
    )


def test_control_store_reports_exact_browser_profile_and_account_scope(
    tmp_path: Path,
) -> None:
    full_control = ZhilianControlStore(tmp_path / "full.sqlite3")
    part_control = ZhilianControlStore(
        tmp_path / "part.sqlite3",
        profile_id=ZHILIAN_PART_TIME_PLATFORM_ID,
    )

    assert full_control.status()["browserProfileId"] == ZHILIAN_PLATFORM_ID
    assert part_control.status()["browserProfileId"] == ZHILIAN_PART_TIME_PLATFORM_ID
    assert full_control.status()["accountScope"] != part_control.status()[
        "accountScope"
    ]


def test_runner_refuses_control_store_from_another_zhilian_account(
    tmp_path: Path,
) -> None:
    config = replace(
        _config(tmp_path),
        profile_id=ZHILIAN_PART_TIME_PLATFORM_ID,
    )
    runner = ZhilianAutoApplyRunner(
        config=config,
        browser_runtime=object(),
        ledger=ZhilianApplyLedger(tmp_path / "part.sqlite3"),
        control_store=ZhilianControlStore(tmp_path / "full.sqlite3"),
        approval_store=PlatformExecutionApprovalStore(
            tmp_path / "part_approvals.sqlite3"
        ),
    )

    with pytest.raises(ZhilianSafetyStop) as mismatch:
        runner._assert_live_gate()

    assert mismatch.value.reason_code == "account_binding_changed"


def test_audit_session_only_checks_login_and_default_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = replace(
        _config(tmp_path),
        profile_id=ZHILIAN_PART_TIME_PLATFORM_ID,
    )

    class FakePage:
        url = "https://i.zhaopin.com/resume"

    class FakeContext:
        def new_page(self) -> FakePage:
            return FakePage()

    class FakeBrowserRuntime:
        def __init__(self) -> None:
            self.options = None

        @contextmanager
        def open_context(self, options):
            self.options = options
            yield FakeContext()

    runtime = FakeBrowserRuntime()
    runner = ZhilianAutoApplyRunner(
        config=config,
        browser_runtime=runtime,
        ledger=ZhilianApplyLedger(tmp_path / "part.sqlite3"),
        control_store=ZhilianControlStore(
            tmp_path / "part.sqlite3",
            profile_id=ZHILIAN_PART_TIME_PLATFORM_ID,
        ),
        approval_store=PlatformExecutionApprovalStore(
            tmp_path / "part_approvals.sqlite3"
        ),
    )
    monkeypatch.setattr(
        runner,
        "_assert_resume_preflight",
        lambda _page: {
            "fileName": "简历（1）.pdf",
            "status": "verified_default_attachment",
            "resumeSha256": config.resume_sha256,
        },
    )
    monkeypatch.setattr(
        runner,
        "_discover_keyword",
        lambda *_args, **_kwargs: pytest.fail("audit must not discover jobs"),
    )

    result = runner.audit_session()

    assert result["status"] == "verified_read_only"
    assert result["jobDiscoveryPerformed"] is False
    assert result["applicationsSubmitted"] == 0
    assert result["messagesSent"] == 0
    assert result["externalWritePerformed"] is False
    assert runtime.options.adapter_id == ZHILIAN_PART_TIME_PLATFORM_ID
    assert runtime.options.headless is True
    assert runtime.options.permission.value == "read_only"


def test_audit_session_refuses_when_external_writes_are_enabled(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    control = ZhilianControlStore(tmp_path / "zhilian.sqlite3")
    approvals = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")
    _arm_zhilian(
        control,
        approvals,
        ledger,
        config,
        actor="user",
        note="test",
    )
    runner = ZhilianAutoApplyRunner(
        config=config,
        browser_runtime=object(),
        ledger=ledger,
        control_store=control,
        approval_store=approvals,
    )

    with pytest.raises(ZhilianSafetyStop) as writes_on:
        runner.audit_session()

    assert writes_on.value.reason_code == "read_only_audit_requires_writes_off"


def test_salary_parser_supports_common_monthly_formats() -> None:
    assert salary_monthly_bounds("1-1.5万/月") == (10_000, 15_000)
    assert salary_monthly_bounds("10-20K·13薪") == (10_000, 20_000)
    assert salary_monthly_bounds("10000-18000元/月") == (10_000, 18_000)
    assert salary_monthly_bounds("薪资面议") is None
    assert salary_monthly_bounds("300元/天") is None


def test_detail_header_facts_keep_location_bound_to_salary_row() -> None:
    salary, location, updated = extract_detail_header_facts(
        "更新时间 8月7日\nAPP\n微信扫码分享\n举报",
        "1-1.5万\n北京 海淀区\n1-3年\n本科\n全职\n立即投递",
    )

    assert salary == "1-1.5万"
    assert location == "北京 海淀区"
    assert updated == "8月7日"


def test_search_url_is_forced_to_configured_beijing_city() -> None:
    source = "https://www.zhaopin.com/sou/jl702/kw1A800K0/p1"

    assert search_url_for_city(source, "530") == (
        "https://www.zhaopin.com/sou/jl530/kw1A800K0/p1"
    )


def test_search_url_supports_the_nationwide_city_scope() -> None:
    source = "https://www.zhaopin.com/sou/jl530/kw1A800K0/p1"

    assert search_url_for_city(source, "489") == (
        "https://www.zhaopin.com/sou/jl489/kw1A800K0/p1"
    )


def test_default_attachment_resume_uses_platform_file_id_binding() -> None:
    payload = {
        "statusCode": 200,
        "data": {
            "defaultAttachmentPath": "file-1",
            "defaultAttachmentType": "attachment",
            "fileList": [
                {
                    "fileId": "file-1",
                    "fileName": "简历（1）.pdf",
                    "status": 1,
                    "auditStatus": 1,
                }
            ],
        },
    }

    evidence = validate_default_attachment_resume(payload, "简历（1）.pdf")

    assert evidence["fileId"] == "file-1"
    assert evidence["status"] == "verified_default_attachment"


def test_default_attachment_resume_rejects_non_default_expected_file() -> None:
    payload = {
        "statusCode": 200,
        "data": {
            "defaultAttachmentPath": "file-2",
            "defaultAttachmentType": "attachment",
            "fileList": [
                {
                    "fileId": "file-1",
                    "fileName": "简历（1）.pdf",
                    "status": 1,
                    "auditStatus": 1,
                }
            ],
        },
    }

    with pytest.raises(ValueError, match="不是当前默认投递附件"):
        validate_default_attachment_resume(payload, "简历（1）.pdf")


def test_attachment_selection_plan_can_target_one_non_default_mobile_resume() -> None:
    payload = {
        "statusCode": 200,
        "data": {
            "defaultAttachmentPath": "file-default",
            "defaultAttachmentType": "attachment",
            "fileList": [
                {
                    "fileId": "file-default",
                    "fileName": "简历（基础版）.pdf",
                    "status": 1,
                    "auditStatus": 1,
                },
                {
                    "fileId": "file-target",
                    "fileName": "简历（甲公司-AI工程师）.pdf",
                    "status": 1,
                    "auditStatus": 1,
                },
            ],
        },
    }

    selection = plan_attachment_resume_selection(
        payload,
        "简历（甲公司-AI工程师）.pdf",
    )

    assert selection == {
        "fileName": "简历（甲公司-AI工程师）.pdf",
        "fileId": "file-target",
        "defaultFileId": "file-default",
        "availableCount": 2,
        "isDefault": False,
        "selectionAction": "set_default_required",
        "defaultAttachmentType": "attachment",
        "status": "verified_available_attachment",
    }


def test_attachment_selection_plan_rejects_duplicate_exact_filenames() -> None:
    payload = {
        "statusCode": 200,
        "data": {
            "defaultAttachmentPath": "file-1",
            "defaultAttachmentType": "attachment",
            "fileList": [
                {
                    "fileId": "file-1",
                    "fileName": "简历（甲公司-AI工程师）.pdf",
                    "status": 1,
                    "auditStatus": 1,
                },
                {
                    "fileId": "file-2",
                    "fileName": "简历（甲公司-AI工程师）.pdf",
                    "status": 1,
                    "auditStatus": 1,
                },
            ],
        },
    }

    with pytest.raises(ValueError, match="多个同名"):
        plan_attachment_resume_selection(
            payload,
            "简历（甲公司-AI工程师）.pdf",
        )


def test_filter_uses_ten_thousand_salary_and_sixty_two_day_window(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    now = datetime(2026, 8, 10, 12, tzinfo=timezone(timedelta(hours=8)))

    accepted = evaluate_job(_job(), config, now=now)
    low_salary = evaluate_job(_job(salary="8-15K"), config, now=now)
    stale = evaluate_job(_job(updated="2026-05-01"), config, now=now)

    assert accepted.eligible is True
    assert accepted.salary_low == 15_000
    assert low_salary.eligible is False
    assert "月薪下限" in low_salary.reason
    assert stale.eligible is False
    assert "超过62天" in stale.reason


def test_filter_can_explicitly_ignore_old_or_missing_update_time(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path, ignore_update_time=True)
    now = datetime(2026, 8, 11, 12, tzinfo=timezone(timedelta(hours=8)))

    stale = evaluate_job(_job(updated="2024-01-01"), config, now=now)
    missing = evaluate_job(_job(updated=""), config, now=now)

    assert stale.eligible is True
    assert missing.eligible is True
    assert "忽略更新时间" in stale.reason


def test_part_time_filter_can_have_no_monthly_salary_floor(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        minimum_monthly_salary=0,
        require_remote=True,
        required_engagement_terms=("兼职",),
        allow_non_monthly_compensation=True,
        minimum_relevance=1,
    )

    low_monthly = evaluate_job(
        _job(salary="500-800元/月", body="远程兼职 Python 开发"),
        config,
    )
    daily = evaluate_job(
        _job(salary="100-200元/天", body="居家远程兼职 数据处理"),
        config,
    )

    assert low_monthly.eligible is True
    assert low_monthly.salary_low == 500
    assert daily.eligible is True
    assert daily.salary_low is None


def test_filter_can_allow_missing_location_but_not_explicit_non_beijing(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path, allow_unknown_location=True)

    missing = evaluate_job(_job(location=""), config)
    explicit_non_beijing = evaluate_job(_job(location="上海 浦东新区"), config)

    assert missing.eligible is True
    assert explicit_non_beijing.eligible is False
    assert "不在允许城市" in explicit_non_beijing.reason


def test_filter_allows_broad_software_and_code_role(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        adjacent_terms=("软件工程", "测试开发", "自动化测试"),
    )
    decision = evaluate_job(
        replace(_job(body="负责软件工程、测试开发与自动化测试"), title="测试开发工程师"),
        config,
    )

    assert decision.eligible is True


def test_filter_allows_nationwide_remote_and_high_relevance_negotiable(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    decision = evaluate_job(
        _job(
            salary="薪资面议",
            location="上海·远程办公",
            body=(
                "负责AI Agent、智能体、多Agent、大模型应用、RAG知识库、"
                "Tool Calling、MCP、Python和FastAPI平台"
            ),
        ),
        config,
    )

    assert decision.eligible is True
    assert decision.remote is True
    assert decision.negotiable is True


@pytest.mark.parametrize("remote_label", ["居家办公", "在家办公", "远程办公"])
def test_filter_accepts_explicit_home_work_labels(
    tmp_path: Path,
    remote_label: str,
) -> None:
    config = _config(tmp_path)
    decision = evaluate_job(
        _job(location=f"上海·{remote_label}"),
        config,
    )

    assert decision.eligible is True
    assert decision.remote is True


def test_remote_part_time_profile_accepts_daily_paid_explicit_home_work(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_monthly_salary=1_000,
        minimum_relevance=1,
        primary_terms=("python", "翻译", "视频剪辑"),
        adjacent_terms=(),
        require_remote=True,
        required_engagement_terms=("兼职", "项目制", "远程实习"),
        allow_non_monthly_compensation=True,
    )
    decision = evaluate_job(
        replace(
            _job(
                salary="300元/天",
                location="",
                body="居家办公，Python数据处理兼职，可异地交付",
            ),
            title="Python数据处理兼职",
        ),
        config,
    )

    assert decision.eligible is True
    assert decision.remote is True
    assert decision.salary_low is None


def test_remote_part_time_profile_rejects_remote_full_time_role(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        primary_terms=("python",),
        adjacent_terms=(),
        require_remote=True,
        required_engagement_terms=("兼职", "项目制"),
    )
    decision = evaluate_job(
        replace(
            _job(location="全国·远程办公", body="Python远程开发，全职"),
            title="Python远程开发工程师",
        ),
        config,
    )

    assert decision.eligible is False
    assert "未明确标注" in decision.reason


def test_remote_part_time_profile_rejects_explicit_onsite_requirement(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        primary_terms=("视频剪辑",),
        adjacent_terms=(),
        require_remote=True,
        required_engagement_terms=("兼职",),
        allow_non_monthly_compensation=True,
    )
    decision = evaluate_job(
        replace(
            _job(
                salary="200元/天",
                location="北京",
                body="视频剪辑兼职；不支持远程，必须到岗",
            ),
            title="视频剪辑兼职",
        ),
        config,
    )

    assert decision.eligible is False
    assert "线下或到岗" in decision.reason


def test_remote_part_time_profile_rejects_fixed_store_even_with_online_label(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        primary_terms=("资料录入",),
        adjacent_terms=(),
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(body="线上兼职，负责资料录入"),
            title="整理资源录入员，固定店面，有空调不冷不热",
        ),
        config,
    )

    assert decision.eligible is False
    assert "固定店面" in decision.reason


def test_remote_part_time_profile_rejects_online_only_without_explicit_remote(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        primary_terms=("资料录入",),
        adjacent_terms=(),
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(body="线上兼职，负责资料录入"),
            title="资料录入兼职",
        ),
        config,
    )

    assert decision.eligible is False
    assert "没有明确远程" in decision.reason


def test_remote_part_time_profile_allows_explicit_home_work_without_store_visit(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        primary_terms=("资料录入",),
        adjacent_terms=(),
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(body="居家办公，线上兼职，无需到店，负责资料录入"),
            title="资料录入兼职",
        ),
        config,
    )

    assert decision.eligible is True
    assert decision.remote is True


def test_remote_part_time_profile_rejects_store_shift_despite_remote_marker(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        primary_terms=("视频剪辑",),
        adjacent_terms=(),
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(body="支持远程，门店坐班完成视频剪辑兼职"),
            title="视频剪辑兼职",
        ),
        config,
    )

    assert decision.eligible is False
    assert "门店坐班" in decision.reason


def test_filter_allows_generic_development_title_with_weak_ai_relation(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    decision = evaluate_job(
        replace(
            _job(
                location="北京 海淀区",
                body="公司也探索AI平台与知识库，岗位主要负责普通软件开发",
            ),
            title="通用软件开发初级技术员到项目经理的全职位招聘",
        ),
        config,
    )

    assert decision.eligible is True


def test_filter_allows_adjacent_python_only_role_at_broad_threshold(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path, minimum_relevance=1)
    decision = evaluate_job(
        replace(_job(body=""), title="Python Engineer"),
        config,
    )

    assert decision.eligible is True


def test_filter_allows_generic_ai_technical_title_at_broad_threshold(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path, minimum_relevance=1)
    decision = evaluate_job(
        replace(_job(body=""), title="AI 产品经理"),
        config,
    )

    assert decision.eligible is True


def test_filter_rejects_sales_even_when_title_is_ai_related(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path, minimum_relevance=1)
    decision = evaluate_job(
        replace(_job(body="负责AI Agent与大模型产品推广"), title="AI 人工智能销售"),
        config,
    )

    assert decision.eligible is False
    assert "销售" in decision.reason


def test_filter_rejects_remote_new_media_operation_even_when_ai_related(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(
                location="全国·远程办公",
                body="远程办公兼职，使用AI工具完成内容生产和账号日常维护",
            ),
            title="AI新媒体运营兼职",
        ),
        config,
    )

    assert decision.eligible is False
    assert "新媒体运营" in decision.reason


def test_filter_allows_code_role_that_automates_operations(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(
                location="全国·远程办公",
                body="远程办公兼职，负责Python脚本和运营自动化平台开发",
            ),
            title="运营自动化开发工程师兼职",
        ),
        config,
    )

    assert decision.eligible is True


def test_filter_allows_code_role_that_develops_data_collection(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(
                location="全国·远程办公",
                body="远程办公兼职，负责Python爬虫和数据采集脚本开发",
            ),
            title="数据采集开发工程师兼职",
        ),
        config,
    )

    assert decision.eligible is True


def test_filter_does_not_treat_the_search_keyword_as_remote_jd_evidence(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    job = replace(
        _job(
            location="上海 杨浦区",
            body="全远程 开发\n负责Python接口开发，岗位性质为兼职",
        ),
        title="Python软件开发工程师（兼职）",
        discovered_keyword="全远程 开发",
    )

    decision = evaluate_job(job, config)

    assert decision.eligible is False
    assert "远程办公或居家办公" in decision.reason


def test_filter_keeps_remote_evidence_outside_the_search_keyword(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    job = replace(
        _job(
            location="上海 杨浦区",
            body="全远程 开发\n岗位支持远程办公，负责Python接口开发，兼职",
        ),
        title="Python软件开发工程师（兼职）",
        discovered_keyword="全远程 开发",
    )

    assert evaluate_job(job, config).eligible is True


def test_filter_rejects_live_remote_ai_coaching_role(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(
                location="全国·远程办公",
                body="远程办公兼职，在线实时进行AI工具使用指导",
            ),
            title="AI工具陪练老师兼职",
        ),
        config,
    )

    assert decision.eligible is False
    assert any(term in decision.reason for term in ("陪练", "老师"))


@pytest.mark.parametrize(
    ("title", "excluded_term"),
    [
        ("舆情行业专家兼职顾问（可远程）", "行业专家"),
        ("自媒体短剧推广（远程兼职）", "推广"),
        ("纯发视频兼职-居家办公", "发视频"),
        ("数据采集（远程兼职）", "数据采集"),
        ("教培运营（远程兼职）", "运营"),
        ("线上助教（居家兼职）", "助教"),
        ("纯线上英语兼职无需教资", "无需教资"),
        ("小白副业语音岗位时间自由", "语音岗位"),
        ("福州话方言语音转写（居家兼职）", "语音转写"),
        ("AI短视频配音兼职", "配音"),
        ("结构工程师-接受远程办公", "结构工程师"),
        ("对日开发初级技术员到项目经理的全职位招聘", "对日开发"),
        ("平面设计师（远程兼职）", "平面设计"),
        ("视觉设计项目合作（居家办公）", "视觉设计"),
    ],
)
def test_filter_rejects_non_code_expert_or_structural_roles(
    tmp_path: Path,
    title: str,
    excluded_term: str,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(
                location="全国·远程办公",
                body="远程办公兼职，涉及知识库资料整理和信息研究",
            ),
            title=title,
        ),
        config,
    )

    assert decision.eligible is False
    assert excluded_term in decision.reason


def test_filter_rejects_remote_content_director_role(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        minimum_relevance=1,
        require_remote=True,
        required_engagement_terms=("兼职",),
    )
    decision = evaluate_job(
        replace(
            _job(
                location="全国·远程办公",
                body="远程办公兼职，制作AI科技内容和短视频",
            ),
            title="短视频编导剪辑（AI科技内容／兼职）",
        ),
        config,
    )

    assert decision.eligible is False
    assert "编导" in decision.reason


def test_filter_never_uses_city_mentioned_only_in_body(tmp_path: Path) -> None:
    config = _config(tmp_path)
    decision = evaluate_job(
        _job(
            location="济南 历城区",
            body="负责AI Agent、RAG知识库和Python工程开发，与北京团队协作",
        ),
        config,
    )

    assert decision.eligible is False
    assert "不在允许城市" in decision.reason


def test_config_rejects_application_interval_below_thirty_seconds(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)

    with pytest.raises(ValueError, match="30秒"):
        replace(config, minimum_interval_seconds=29).validate()


def test_unknown_outcome_is_a_durable_no_retry_item(tmp_path: Path) -> None:
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")
    run_id = ledger.start_run(mode="live", config_hash="a" * 64)
    job = _job()

    ledger.record(
        job,
        run_id=run_id,
        decision="click_started",
        reason="click consumed",
        relevance=10,
    )

    assert ledger.has_terminal_job(job.job_id) is True
    blockers = ledger.unresolved_unknowns()
    assert len(blockers) == 1
    assert blockers[0]["job_id"] == job.job_id


def test_owner_can_reconcile_unknown_as_success(tmp_path: Path) -> None:
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")
    run_id = ledger.start_run(mode="live", config_hash="a" * 64)
    job = _job()
    ledger.record(
        job,
        run_id=run_id,
        decision="unknown",
        reason="平台结果不明且不重试",
        relevance=10,
        execution_preview_id="preview-1",
    )

    resolved = ledger.reconcile_unknown_as_success(
        job.job_id,
        reason="账号所有者在智联求职进展确认已经投递",
    )

    assert resolved["decision"] == "success"
    assert ledger.unresolved_unknowns() == []


def test_single_unknown_click_is_recorded_without_stopping_other_jobs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(tmp_path)
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")
    runner = ZhilianAutoApplyRunner(
        config=config,
        browser_runtime=object(),
        ledger=ledger,
        control_store=ZhilianControlStore(tmp_path / "zhilian.sqlite3"),
        approval_store=PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3"),
    )
    run_id = ledger.start_run(mode="live", config_hash=config.fingerprint())

    class UnknownControl:
        def click(self, *, timeout: int) -> None:
            raise RuntimeError(f"click result lost after {timeout}ms")

    monkeypatch.setattr(
        runner,
        "_apply_control",
        lambda page: (
            UnknownControl(),
            {"state": "ready", "text": "立即投递", "count": 1, "enabled": True},
        ),
    )
    monkeypatch.setattr(
        runner,
        "_register_and_consume",
        lambda **kwargs: ("preview-unknown", object()),
    )

    clicked_at = runner._live_apply_one(
        context=object(),
        page=object(),
        job=_job(),
        run_id=run_id,
        decision=evaluate_job(_job(), config),
        campaign_id="campaign-1",
        last_click_at=None,
    )

    assert clicked_at is not None
    assert ledger.status(limit=1)["jobs"][0]["decision"] == "unknown"


def test_terminal_dedup_checks_company_title_and_url(tmp_path: Path) -> None:
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")
    run_id = ledger.start_run(mode="live", config_hash="a" * 64)
    original = _job()
    ledger.record(
        original,
        run_id=run_id,
        decision="success",
        reason="平台明确回显成功",
        relevance=10,
    )
    same_company_title = ZhilianJob(
        job_id="job_200002",
        url="https://www.zhaopin.com/jobdetail/job_200002.htm",
        title=original.title,
        company=original.company,
        salary_text=original.salary_text,
        location_text=original.location_text,
        updated_text=original.updated_text,
        body_text=original.body_text,
    )

    assert ledger.has_terminal_match(same_company_title) is True


def test_live_gate_requires_exact_zhilian_application_only_scope(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    control = ZhilianControlStore(tmp_path / "zhilian.sqlite3")
    approvals = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")
    runner = ZhilianAutoApplyRunner(
        config=config,
        browser_runtime=object(),  # Live browser is not opened by this gate test.
        ledger=ledger,
        control_store=control,
        approval_store=approvals,
    )

    with pytest.raises(ZhilianSafetyStop) as switch_off:
        runner._assert_live_gate()
    assert switch_off.value.reason_code == "zhilian_switch_off"

    armed = _arm_zhilian(
        control,
        approvals,
        ledger,
        config,
        actor="user",
        note="test",
    )
    campaign = runner._assert_live_gate()

    assert armed["control"]["armed"] is True
    assert campaign["pluginName"] == "zhilian_candidate"
    assert campaign["maxHrMessages"] == 0


def test_zhilian_controls_do_not_mutate_boss_controls(
    tmp_path: Path,
) -> None:
    boss_store = CandidateAutomationStore(tmp_path / "candidate.sqlite3")
    boss_access = BossPlatformAccessController.for_database_directory(tmp_path)
    _ready_boss(boss_access)
    boss = _arm_boss(
        boss_store,
        boss_access,
        note="test boss arm",
    )
    boss_before = _boss_snapshot(boss_store, boss_access)
    config = _config(tmp_path)
    control = ZhilianControlStore(tmp_path / "zhilian.sqlite3")
    approvals = PlatformExecutionApprovalStore(
        tmp_path / "zhilian_approvals.sqlite3"
    )
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")

    _arm_zhilian(
        control,
        approvals,
        ledger,
        config,
        actor="user",
        note="test zhilian arm",
    )
    _disarm_zhilian(
        control,
        approvals,
        actor="user",
        note="test zhilian stop",
    )
    boss_after = _boss_snapshot(boss_store, boss_access)

    assert boss["status"]["armed"] is True
    assert boss_before["armed"] is True
    assert boss_after["armed"] is True
    assert boss_after["runtime"] == boss_before["runtime"]
    assert boss_after["externalWriteInterlock"] == boss_before[
        "externalWriteInterlock"
    ]


def test_replaced_zhilian_authorization_stops_old_runner(tmp_path: Path) -> None:
    config = _config(tmp_path)
    control = ZhilianControlStore(tmp_path / "zhilian.sqlite3")
    approvals = PlatformExecutionApprovalStore(tmp_path / "approvals.sqlite3")
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")
    runner = ZhilianAutoApplyRunner(
        config=config,
        browser_runtime=object(),
        ledger=ledger,
        control_store=control,
        approval_store=approvals,
    )
    first = _arm_zhilian(
        control,
        approvals,
        ledger,
        config,
        actor="user",
        note="first",
    )
    old_authorization = first["control"]["authorizationId"]
    _disarm_zhilian(
        control,
        approvals,
        actor="user",
        note="stop",
    )
    _arm_zhilian(
        control,
        approvals,
        ledger,
        config,
        actor="user",
        note="second",
    )

    with pytest.raises(ZhilianSafetyStop) as replaced:
        runner._assert_live_gate(expected_authorization_id=old_authorization)

    assert replaced.value.reason_code == "authorization_replaced"


def test_parallel_status_reports_both_armed_with_isolated_stores(
    tmp_path: Path,
) -> None:
    boss_store = CandidateAutomationStore(tmp_path / "candidate.sqlite3")
    boss_access = BossPlatformAccessController.for_database_directory(tmp_path)
    _ready_boss(boss_access)
    _arm_boss(boss_store, boss_access, note="test")
    config = _config(tmp_path)
    control = ZhilianControlStore(tmp_path / "zhilian.sqlite3")
    approvals = PlatformExecutionApprovalStore(
        tmp_path / "zhilian_approvals.sqlite3"
    )
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")
    _arm_zhilian(
        control,
        approvals,
        ledger,
        config,
        actor="user",
        note="test",
    )

    status = _combined_status(
        boss_store,
        boss_access,
        control,
        approvals,
        ledger,
        expected_zhilian_config_hash=config.fingerprint(),
    )

    assert status["status"] == "both_armed"
    assert status["parallelSupported"] is True
    assert status["withinPlatformExecution"] == "serial_single_sender"

    _disarm_boss(boss_store, boss_access)


def test_doctor_ignores_boss_state_and_checks_only_zhilian_controls(
    tmp_path: Path,
) -> None:
    boss_store = CandidateAutomationStore(tmp_path / "candidate.sqlite3")
    boss_access = BossPlatformAccessController.for_database_directory(tmp_path)
    _ready_boss(boss_access)
    _arm_boss(boss_store, boss_access, note="test")
    approvals = PlatformExecutionApprovalStore(
        tmp_path / "zhilian_approvals.sqlite3"
    )
    ledger = ZhilianApplyLedger(tmp_path / "zhilian.sqlite3")
    control = ZhilianControlStore(tmp_path / "zhilian.sqlite3")

    blockers = _control_blockers(control, approvals, ledger)

    assert blockers == []
