from __future__ import annotations

import pytest

from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.candidate_automation_cli import build_parser
from desktop_reply_agent.company_research_execution import (
    BING_RSS_SEARCH_URL,
    SO360_SEARCH_URL,
    TAVILY_SEARCH_URL,
    CompanyResearchExecutionService,
    CompanySearchResult,
    PublicWebCompanySearchProvider,
    TavilyCompanySearchProvider,
    _company_aliases,
    _result_matches_company,
    create_company_search_provider,
)


class FakeSearchProvider:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def search(
        self,
        query: str,
        *,
        maximum_results: int = 5,
    ) -> list[CompanySearchResult]:
        self.calls.append((query, maximum_results))
        return [
            CompanySearchResult(
                title="甲公司官网",
                url="https://company.example.com/about",
                content="甲公司公开介绍其主营企业智能体平台。",
                score=0.96,
            ),
            CompanySearchResult(
                title="行业媒体报道",
                url="https://news.example.com/company-a",
                content="行业媒体报道甲公司正在服务制造业客户。",
                score=0.72,
                published_at="2026-06-01",
            ),
        ]


def _repository(tmp_path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    profile = CandidateProfile(
        education="本科",
        preferred_employment_types=["全职"],
        skills=["Python", "Agent"],
    )
    repository.save_profile(profile)
    opportunity = JobOpportunity(
        "job_a",
        company_name="甲公司",
        job_title="AI Agent工程师",
        company_identity_key="https://jobs.example.com/company/a",
        company_identity_source="platform_company_url",
        employment_type="全职",
        jd_text="负责企业AI Agent、知识库检索与工作流可靠性建设。",
    )
    repository.upsert_opportunity(opportunity)
    repository.save_assessment(analyze_opportunity(profile, opportunity))
    return repository


def test_preview_builds_one_deterministic_sourced_search_task(tmp_path) -> None:
    repository = _repository(tmp_path)
    service = CompanyResearchExecutionService(repository)

    first = service.preview_next()
    second = service.preview_next()

    assert first["status"] == "ready"
    assert first["task"] == second["task"]
    assert first["task"]["opportunityId"] == "job_a"
    assert first["task"]["category"] == "company_overview"
    assert "甲公司" in first["task"]["query"]
    assert first["task"]["scope"] == "company"


def test_execute_records_search_as_unverified_evidence_with_audit_events(
    tmp_path,
) -> None:
    repository = _repository(tmp_path)
    provider = FakeSearchProvider()
    service = CompanyResearchExecutionService(repository, provider)

    result = service.execute_next(maximum_results=2)

    assert provider.calls == [("甲公司 官网 主营业务 产品 客户", 2)]
    assert result["status"] == "completed"
    assert result["verificationRequired"] is True
    assert len(result["recordedEvidence"]) == 2
    for item in result["recordedEvidence"]:
        assert item["claim_type"] == "reported_claim"
        assert item["source_type"] == "public_web"
        assert item["source_tier"] == "secondary"
        assert item["source_url"].startswith("https://")
        assert 45 <= item["confidence"] <= 70

    events = repository.list_events("job_a")
    event_types = [event.event_type for event in events]
    assert "company_research_search_started" in event_types
    assert "company_research_search_completed" in event_types

    next_task = service.preview_next()
    assert next_task["status"] == "ready"
    assert next_task["task"]["category"] == "company_stage"


def test_execute_requires_a_search_provider(tmp_path) -> None:
    service = CompanyResearchExecutionService(_repository(tmp_path))

    with pytest.raises(RuntimeError, match="搜索提供方"):
        service.execute_next()


def test_policy_execution_is_opt_in_and_prioritizes_replied_company(tmp_path) -> None:
    repository = _repository(tmp_path)
    second = JobOpportunity(
        "job_reply",
        company_name="甲公司",
        job_title="平台工程师",
        employment_type="全职",
        recruiter_reply_count=1,
        recruiter_last_reply_at="2026-08-20T09:00:00+00:00",
    )
    repository.upsert_opportunity(second)
    repository.save_assessment(
        analyze_opportunity(repository.load_profile(), second)
    )
    provider = FakeSearchProvider()
    service = CompanyResearchExecutionService(repository, provider)

    assert service.preview_policy_next()["status"] == "disabled"
    repository.save_company_research_policy(
        expected_version=0,
        enabled=True,
        strategy="light_all_then_deep_on_reply",
    )

    preview = service.preview_policy_next()
    assert preview["status"] == "ready"
    assert preview["task"]["opportunityId"] == "job_reply"
    assert preview["task"]["phase"] == "deep"

    result = service.execute_policy_next(maximum_results=2)
    assert result["status"] == "completed"
    assert result["task"]["phase"] == "deep"


class FakeResponse:
    status_code = 200

    @staticmethod
    def json() -> dict[str, object]:
        return {
            "results": [
                {
                    "title": " 有效结果 ",
                    "url": "https://example.com/company",
                    "content": " 公开资料内容 ",
                    "score": 0.8,
                },
                {
                    "title": "本地文件",
                    "url": "file:///tmp/company.txt",
                    "content": "不应被接收",
                },
                {
                    "title": "",
                    "url": "https://example.com/empty",
                    "content": "缺少标题",
                },
            ]
        }


class FakeHttpClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def post(self, url: str, *, json: dict[str, object]) -> FakeResponse:
        self.calls.append((url, json))
        return FakeResponse()


def test_tavily_adapter_sends_bounded_request_and_filters_invalid_results() -> None:
    client = FakeHttpClient()
    provider = TavilyCompanySearchProvider("", client)

    results = provider.search("  甲公司   主营业务  ", maximum_results=99)

    assert client.calls[0][0] == TAVILY_SEARCH_URL
    assert client.calls[0][1]["query"] == "甲公司 主营业务"
    assert client.calls[0][1]["max_results"] == 10
    assert client.calls[0][1]["include_answer"] is False
    assert len(results) == 1
    assert results[0].title == "有效结果"
    assert results[0].content == "公开资料内容"


class FakeRssResponse:
    status_code = 200
    text = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
  <item>
    <title>甲公司官网</title>
    <link>https://company.example.com/about</link>
    <description>甲公司提供&lt;b&gt;企业智能体&lt;/b&gt;产品。</description>
    <pubDate>Tue, 28 Jul 2026 19:33:00 GMT</pubDate>
  </item>
  <item>
    <title>Bing内部页</title>
    <link>https://www.bing.com/search?q=company</link>
    <description>不应保存。</description>
  </item>
</channel></rss>"""


class FakeRssClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def get(
        self,
        url: str,
        *,
        params: dict[str, object],
    ) -> FakeRssResponse:
        self.calls.append((url, params))
        if url == SO360_SEARCH_URL:
            return type("EmptyHtmlResponse", (), {"status_code": 200, "text": "<html></html>"})()
        return FakeRssResponse()


def test_public_web_adapter_searches_without_key_and_parses_rss() -> None:
    client = FakeRssClient()
    provider = PublicWebCompanySearchProvider(client)

    results = provider.search("  甲公司   AI Agent  ", maximum_results=20)

    assert client.calls == [
        (SO360_SEARCH_URL, {"q": "甲公司 AI Agent"}),
        (
            BING_RSS_SEARCH_URL,
            {
                "q": "甲公司 AI Agent",
                "format": "rss",
                "count": 10,
                "setlang": "zh-Hans",
            },
        )
    ]
    assert len(results) == 1
    assert results[0].title == "甲公司官网"
    assert results[0].content == "甲公司提供 企业智能体 产品。"
    assert results[0].published_at == "2026-07-28"
    assert results[0].score < 0.7


class FakeSo360Response:
    status_code = 200
    text = """
<html><body><ul>
<li class="res-list"><h3 class="res-title"><a
 data-mdurl="https://court.example.cn/case/1"
 href="https://www.so.com/link?m=redirect">甲公司劳动争议开庭公告</a></h3>
<p class="res-desc"><span>2026年8月18日 - </span>甲公司劳动争议案件公开开庭信息。</p></li>
</ul></body></html>
"""


class FakeSo360Client:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def get(self, url: str, *, params: dict[str, object]) -> FakeSo360Response:
        self.calls.append((url, params))
        return FakeSo360Response()


def test_public_web_adapter_prefers_relevant_chinese_public_results() -> None:
    client = FakeSo360Client()
    provider = PublicWebCompanySearchProvider(client)

    results = provider.search("甲公司 劳动仲裁 开庭公告", maximum_results=5)

    assert client.calls == [
        (SO360_SEARCH_URL, {"q": "甲公司 劳动仲裁 开庭公告"})
    ]
    assert len(results) == 1
    assert results[0].title == "甲公司劳动争议开庭公告"
    assert results[0].url == "https://court.example.cn/case/1"
    assert results[0].published_at == "2026-08-18"
    assert results[0].score < 0.7


def test_company_search_factory_defaults_to_keyless_provider() -> None:
    provider = create_company_search_provider()
    try:
        assert isinstance(provider, PublicWebCompanySearchProvider)
    finally:
        provider.close()


def test_company_entity_filter_rejects_single_character_search_noise() -> None:
    irrelevant = CompanySearchResult(
        title="龙真的存在吗",
        url="https://example.com/dragon",
        content="介绍古代神话中的龙。",
        score=0.9,
    )
    relevant = CompanySearchResult(
        title="龙讯旷腾材料计算软件",
        url="https://www.lonxun.com/introduction/",
        content="龙讯旷腾提供材料计算与仿真软件。",
        score=0.9,
    )

    assert "零一万物" in _company_aliases("北京零一万物信息技术")
    assert _result_matches_company("龙讯旷腾", irrelevant) is False
    assert _result_matches_company("龙讯旷腾", relevant) is True


def test_candidate_automation_cli_exposes_preview_and_explicit_execution() -> None:
    parser = build_parser()

    preview = parser.parse_args(["research-plan"])
    execute = parser.parse_args(
        [
            "research-next",
            "--execute",
            "--maximum-results",
            "3",
        ]
    )

    assert preview.command == "research-plan"
    assert execute.command == "research-next"
    assert execute.execute is True
    assert execute.maximum_results == 3
