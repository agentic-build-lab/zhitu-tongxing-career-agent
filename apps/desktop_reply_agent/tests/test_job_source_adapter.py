from __future__ import annotations

import pytest

from desktop_reply_agent.browser_automation import BrowserAutomationError
from desktop_reply_agent.job_source_adapter import (
    GenericStructuredJobAdapter,
    JobDiscoveryRequest,
    extract_job_listings_from_html,
)


JOB_HTML = """
<!doctype html>
<html><head>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "JobPosting",
  "identifier": {"value": "ai-001"},
  "title": "AI算法工程师",
  "description": "<p>负责机器学习模型与Python工程化落地</p>",
  "datePosted": "2026-07-12",
  "employmentType": "FULL_TIME",
  "hiringOrganization": {"@type": "Organization", "name": "未来智能"},
  "jobLocation": {"address": {"addressRegion": "上海", "addressLocality": "浦东"}},
  "baseSalary": {
    "currency": "CNY",
    "value": {"minValue": 18000, "maxValue": 30000, "unitText": "MONTH"}
  },
  "url": "/jobs/ai-001"
}
</script>
</head><body></body></html>
"""


def test_extracts_schema_org_job_posting_without_browser_specific_selectors() -> None:
    results = extract_job_listings_from_html(
        JOB_HTML,
        "https://careers.example.com/openings",
    )

    assert len(results) == 1
    job = results[0]
    assert job.company_name == "未来智能"
    assert job.job_title == "AI算法工程师"
    assert job.city == "上海 浦东"
    assert job.salary_text == "18000-30000 CNY/MONTH"
    assert job.detail_url == "https://careers.example.com/jobs/ai-001"
    assert "Python" in job.jd_text
    assert job.completeness == 100


def test_fallback_job_links_remain_incomplete_leads() -> None:
    html = '<a href="/jobs/123">控制算法工程师岗位</a>'

    results = extract_job_listings_from_html(
        html,
        "https://careers.example.com/openings",
    )

    assert len(results) == 1
    assert results[0].company_name == ""
    assert results[0].detail_url.endswith("/jobs/123")
    assert results[0].completeness < 100


def test_zhaopin_expired_main_job_is_flagged_even_when_full_jd_remains() -> None:
    html = """
    <html><head>
    <script type="application/ld+json">
    {"@context":"https://schema.org","@type":"JobPosting",
     "identifier":{"value":"expired-001"},"title":"AI智能体运营师",
     "description":"完整岗位职责仍然保留，页面也可能继续显示沟通按钮。",
     "hiringOrganization":{"name":"正略钧策"},"url":"/jobdetail/expired.htm"}
    </script></head><body><button>立即沟通</button><script>
    __INITIAL_STATE__={"jobDetail":{"detailedPosition":
    {"positionStatus":4,"jobStatus":4}}};
    </script></body></html>
    """

    results = extract_job_listings_from_html(
        html,
        "https://www.zhaopin.com/jobdetail/expired.htm",
        source="智联招聘",
    )

    assert len(results) == 1
    assert results[0].listing_status == "expired"
    assert "智联主岗位状态码" in results[0].listing_status_reason


def test_expired_detail_page_does_not_import_recommended_job_links_as_main_job() -> None:
    html = """
    <html><body><div>该职位已失效，看看其他机会吧</div>
    <a href="/jobdetail/other.htm">其他AI岗位</a></body></html>
    """

    results = extract_job_listings_from_html(
        html,
        "https://www.zhaopin.com/jobdetail/expired.htm",
        source="智联招聘",
    )

    assert results == []


def test_generic_adapter_rejects_boss_before_constructing_browser_context() -> None:
    class RuntimeMustNotRun:
        @staticmethod
        def open_context(_options):
            raise AssertionError("BOSS URL must be rejected before browser context")

    adapter = GenericStructuredJobAdapter(RuntimeMustNotRun())

    with pytest.raises(BrowserAutomationError, match="统一平台安全门"):
        adapter.discover(
            JobDiscoveryRequest(
                url="https://www.zhipin.com/job_detail/example.html",
                adapter_id="generic_job_page",
            )
        )
