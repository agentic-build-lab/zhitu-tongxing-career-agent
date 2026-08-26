from __future__ import annotations

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.passive_job_intake import PassiveJobIntakeService


JD_TEXT = """
岗位职责：负责智能体工作流设计、检索增强生成、评测体系与线上服务治理；与产品和业务团队协作拆解问题，建立可复现的实验与交付流程。
任职要求：熟悉 Python、SQL、LLM 应用工程、数据分析和自动化测试；能够清晰记录技术决策、风险边界和结果证据；具备良好的跨团队沟通能力。
""".strip()


def test_passive_intake_stores_boss_url_without_opening_it_and_builds_pipeline(
    tmp_path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = PassiveJobIntakeService(repository)

    result = service.import_job(
        {
            "originKind": "public_url",
            "companyName": "示例科技",
            "jobTitle": "AI Agent 工程师",
            "city": "北京",
            "salaryText": "面议",
            "employmentType": "full_time",
            "sourceUrl": "https://www.zhipin.com/job_detail/example.html#tracking",
            "sourceTitle": "用户保存的岗位证据",
            "jdText": JD_TEXT,
        }
    )

    assert result["contractVersion"] == "passive_job_intake_v1"
    assert result["networkAccessPerformed"] is False
    assert result["bossNavigationPerformed"] is False
    pipeline = result["pipeline"]
    assert pipeline["dataQualityState"] == "qualified"
    assert pipeline["listingStatus"] == "needs_live_verification"
    assert pipeline["externalWrite"] is False
    opportunity = repository.get_opportunity(pipeline["opportunityId"])
    assert opportunity is not None
    assert opportunity.source_url == (
        "https://www.zhipin.com/job_detail/example.html"
    )
    assert opportunity.field_provenance["jd_text"] == {
        "source": "passive_user_supplied",
        "originKind": "public_url",
        "observedAt": opportunity.captured_at,
        "networkAccessPerformed": False,
    }
    assert repository.list_job_requirements(opportunity.opportunity_id)


def test_passive_intake_accepts_pasted_jd_without_source_url(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = PassiveJobIntakeService(repository)

    result = service.import_job(
        {
            "originKind": "user_pasted_jd",
            "companyName": "本地证据公司",
            "jobTitle": "数据工程师",
            "city": "",
            "salaryText": "",
            "employmentType": "",
            "sourceUrl": "",
            "sourceTitle": "用户粘贴",
            "jdText": JD_TEXT,
        }
    )

    assert result["pipeline"]["sourceUrlStoredOnly"] is False
    assert result["pipeline"]["networkAccessPerformed"] is False


def test_passive_intake_rejects_short_jd_and_unknown_fields(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    service = PassiveJobIntakeService(repository)
    base = {
        "originKind": "user_pasted_jd",
        "companyName": "示例公司",
        "jobTitle": "工程师",
        "city": "",
        "salaryText": "",
        "employmentType": "",
        "sourceUrl": "",
        "sourceTitle": "",
        "jdText": "太短",
    }

    try:
        service.import_job(base)
    except ValueError as exc:
        assert "至少需要80个字符" in str(exc)
    else:
        raise AssertionError("short JD must be rejected")

    with_unknown = {**base, "jdText": JD_TEXT, "openUrl": True}
    try:
        service.import_job(with_unknown)
    except ValueError as exc:
        assert "未知字段" in str(exc)
    else:
        raise AssertionError("unknown fields must be rejected")
