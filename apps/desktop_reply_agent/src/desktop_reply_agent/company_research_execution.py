from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
import re
from typing import Any, Protocol
from urllib.parse import urlparse
from xml.etree import ElementTree

import httpx

from .company_research import CompanyResearchService
from .career_store import CareerRepository


TAVILY_SEARCH_URL = "https://api.tavily.com/search"
BING_RSS_SEARCH_URL = "https://www.bing.com/search"
SO360_SEARCH_URL = "https://www.so.com/s"

_COMPANY_LEGAL_SUFFIXES = (
    "股份有限公司",
    "有限责任公司",
    "有限公司",
    "西安分公司",
    "分公司",
    "信息技术",
    "网络科技",
    "科技服务",
    "集团",
    "科技",
    "公司",
)
_COMPANY_REGION_PREFIXES = (
    "北京市",
    "上海市",
    "深圳市",
    "广州市",
    "济南市",
    "杭州市",
    "南京市",
    "武汉市",
    "成都市",
    "西安市",
    "苏州市",
    "北京",
    "上海",
    "深圳",
    "广州",
    "济南",
    "杭州",
    "南京",
    "武汉",
    "成都",
    "西安",
    "苏州",
)


def _normalize_company_text(value: str) -> str:
    return "".join(
        re.findall(r"[0-9A-Za-z\u3400-\u9fff]+", value.casefold())
    )


def _company_aliases(company_name: str) -> tuple[str, ...]:
    """Build conservative aliases while rejecting one-character entity keys."""

    normalized = _normalize_company_text(company_name)
    if not normalized:
        return ()
    aliases = {normalized}
    pending = [normalized]
    while pending:
        current = pending.pop()
        for suffix in _COMPANY_LEGAL_SUFFIXES:
            if current.endswith(suffix):
                candidate = current[: -len(suffix)]
                if len(candidate) >= 3 and candidate not in aliases:
                    aliases.add(candidate)
                    pending.append(candidate)
        for prefix in _COMPANY_REGION_PREFIXES:
            if current.startswith(prefix):
                candidate = current[len(prefix) :]
                if len(candidate) >= 3 and candidate not in aliases:
                    aliases.add(candidate)
                    pending.append(candidate)
    return tuple(sorted(aliases, key=lambda item: (-len(item), item)))


def _result_matches_company(
    company_name: str,
    result: "CompanySearchResult",
) -> bool:
    haystack = _normalize_company_text(
        f"{result.title}\n{result.content[:2000]}"
    )
    return any(alias in haystack for alias in _company_aliases(company_name))


def _source_profile(url: str) -> tuple[str, str]:
    """Classify only source families that can be recognized conservatively."""

    host = (urlparse(url).hostname or "").casefold()
    if host.startswith("www."):
        host = host[4:]
    if host.endswith(".gov.cn") or host in {
        "gov.cn",
        "court.gov.cn",
        "wenshu.court.gov.cn",
        "zxgk.court.gov.cn",
    }:
        return "government_registry", "primary"
    if any(
        marker in host
        for marker in (
            "zhipin.com",
            "zhaopin.com",
            "liepin.com",
            "51job.com",
            "jobui.com",
        )
    ):
        return "recruitment_platform", "secondary"
    if any(
        marker in host
        for marker in (
            "kanzhun.com",
            "maimai.cn",
            "nowcoder.com",
            "zhihu.com",
        )
    ):
        return "employee_review", "community"
    if any(
        marker in host
        for marker in (
            "people.com.cn",
            "xinhuanet.com",
            "thepaper.cn",
            "caixin.com",
            "yicai.com",
            "36kr.com",
        )
    ):
        return "news_media", "secondary"
    return "public_web", "secondary"


@dataclass(frozen=True, slots=True)
class CompanySearchResult:
    title: str
    url: str
    content: str
    score: float = 0.0
    published_at: str = ""


class CompanySearchProvider(Protocol):
    def search(
        self,
        query: str,
        *,
        maximum_results: int = 5,
    ) -> list[CompanySearchResult]: ...

    def close(self) -> None: ...


class TavilyCompanySearchProvider:
    """Small HTTP adapter; no Tavily SDK dependency is required."""

    def __init__(
        self,
        api_key: str,
        client: httpx.Client | Any | None = None,
    ) -> None:
        normalized_key = api_key.strip()
        if not normalized_key and client is None:
            raise ValueError("尚未配置TAVILY_API_KEY")
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(timeout=30.0, connect=5.0),
            headers={
                "Authorization": f"Bearer {normalized_key}",
                "Content-Type": "application/json",
            },
        )

    @staticmethod
    def _valid_url(value: str) -> bool:
        parsed = urlparse(value)
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.netloc)
        )

    def search(
        self,
        query: str,
        *,
        maximum_results: int = 5,
    ) -> list[CompanySearchResult]:
        normalized_query = " ".join(query.split())
        if not normalized_query:
            raise ValueError("企业研究查询不能为空")
        try:
            response = self.client.post(
                TAVILY_SEARCH_URL,
                json={
                    "query": normalized_query,
                    "topic": "general",
                    "search_depth": "basic",
                    "max_results": max(
                        1,
                        min(int(maximum_results), 10),
                    ),
                    "include_answer": False,
                    "include_raw_content": False,
                    "include_images": False,
                },
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise RuntimeError("企业研究搜索网络失败或超时") from exc
        if response.status_code >= 400:
            raise RuntimeError(
                "企业研究搜索请求失败，"
                f"HTTP {response.status_code}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("企业研究搜索返回了无效JSON") from exc
        raw_results = payload.get("results", [])
        if not isinstance(raw_results, list):
            raise RuntimeError("企业研究搜索结果必须是列表")
        results: list[CompanySearchResult] = []
        for raw in raw_results:
            if not isinstance(raw, dict):
                continue
            url = str(raw.get("url", "")).strip()
            title = " ".join(str(raw.get("title", "")).split())
            content = " ".join(str(raw.get("content", "")).split())
            if not self._valid_url(url) or not title or not content:
                continue
            try:
                score = float(raw.get("score", 0.0))
            except (TypeError, ValueError):
                score = 0.0
            results.append(
                CompanySearchResult(
                    title=title[:200],
                    url=url,
                    content=content[:5000],
                    score=max(0.0, min(score, 1.0)),
                    published_at=str(
                        raw.get("published_date", "")
                    ).strip()[:80],
                )
            )
        return results

    def close(self) -> None:
        if self._owns_client:
            self.client.close()


class PublicWebCompanySearchProvider:
    """Keyless public search with a Chinese-search primary and RSS fallback."""

    def __init__(
        self,
        client: httpx.Client | Any | None = None,
    ) -> None:
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(timeout=30.0, connect=5.0),
            follow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 CareerResearch/1.0"
                ),
                "Accept": (
                    "text/html,application/xhtml+xml,application/rss+xml,"
                    "application/xml,text/xml"
                ),
            },
        )

    @staticmethod
    def _valid_url(value: str) -> bool:
        parsed = urlparse(value)
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.netloc)
            and parsed.hostname
            not in {"www.bing.com", "bing.com", "www.so.com", "so.com"}
        )

    @staticmethod
    def _clean_text(value: str, maximum: int) -> str:
        without_tags = re.sub(r"<[^>]+>", " ", unescape(value))
        normalized = " ".join(without_tags.split())
        return normalized[:maximum]

    @staticmethod
    def _published_at(value: str) -> str:
        normalized = value.strip()
        if not normalized:
            return ""
        try:
            return parsedate_to_datetime(normalized).date().isoformat()
        except (TypeError, ValueError, OverflowError):
            return normalized[:80]

    @staticmethod
    def _chinese_published_at(value: str) -> str:
        match = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", value)
        if not match:
            return ""
        year, month, day = (int(part) for part in match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return ""

    def _search_so360(
        self,
        query: str,
        *,
        maximum_results: int,
    ) -> list[CompanySearchResult]:
        response = self.client.get(
            SO360_SEARCH_URL,
            params={"q": query},
        )
        if response.status_code >= 400:
            return []
        blocks = re.findall(
            r'<li[^>]*class=["\'][^"\']*\bres-list\b[^"\']*["\'][^>]*>'
            r"(.*?)</li>",
            response.text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        results: list[CompanySearchResult] = []
        for index, block in enumerate(blocks):
            url_match = re.search(
                r'\bdata-mdurl=(["\'])(.*?)\1',
                block,
                flags=re.IGNORECASE | re.DOTALL,
            )
            title_match = re.search(
                r"<h3[^>]*>(.*?)</h3>",
                block,
                flags=re.IGNORECASE | re.DOTALL,
            )
            description_match = re.search(
                r'<p[^>]*class=["\'][^"\']*\bres-desc\b[^"\']*["\'][^>]*>'
                r"(.*?)</p>",
                block,
                flags=re.IGNORECASE | re.DOTALL,
            )
            url = unescape(url_match.group(2)).strip() if url_match else ""
            title = self._clean_text(title_match.group(1), 200) if title_match else ""
            content = (
                self._clean_text(description_match.group(1), 5000)
                if description_match
                else ""
            )
            if not self._valid_url(url) or not title or not content:
                continue
            results.append(
                CompanySearchResult(
                    title=title,
                    url=url,
                    content=content,
                    # Search ranking is discovery evidence, not verified truth.
                    score=max(0.35, 0.64 - index * 0.03),
                    published_at=self._chinese_published_at(content),
                )
            )
            if len(results) >= maximum_results:
                break
        return results

    def _search_bing_rss(
        self,
        query: str,
        *,
        maximum_results: int,
    ) -> list[CompanySearchResult]:
        response = self.client.get(
            BING_RSS_SEARCH_URL,
            params={
                "q": query,
                "format": "rss",
                "count": maximum_results,
                "setlang": "zh-Hans",
            },
        )
        if response.status_code >= 400:
            raise RuntimeError(
                "免密钥企业研究搜索请求失败，"
                f"HTTP {response.status_code}"
            )
        try:
            root = ElementTree.fromstring(response.text)
        except ElementTree.ParseError as exc:
            raise RuntimeError("免密钥企业研究搜索返回了无效结果") from exc
        results: list[CompanySearchResult] = []
        for index, item in enumerate(root.findall("./channel/item")):
            title = self._clean_text(item.findtext("title", ""), 200)
            url = item.findtext("link", "").strip()
            content = self._clean_text(
                item.findtext("description", ""),
                5000,
            )
            if not title or not content or not self._valid_url(url):
                continue
            results.append(
                CompanySearchResult(
                    title=title,
                    url=url,
                    content=content,
                    score=max(0.35, 0.65 - index * 0.03),
                    published_at=self._published_at(
                        item.findtext("pubDate", "")
                    ),
                )
            )
            if len(results) >= maximum_results:
                break
        return results

    def search(
        self,
        query: str,
        *,
        maximum_results: int = 5,
    ) -> list[CompanySearchResult]:
        normalized_query = " ".join(query.split())
        if not normalized_query:
            raise ValueError("企业研究查询不能为空")
        bounded_maximum = max(1, min(int(maximum_results), 10))
        try:
            primary_results = self._search_so360(
                normalized_query,
                maximum_results=bounded_maximum,
            )
            if primary_results:
                return primary_results
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            primary_error = exc
        else:
            primary_error = None
        try:
            return self._search_bing_rss(
                normalized_query,
                maximum_results=bounded_maximum,
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            if primary_error is not None:
                raise RuntimeError("免费企业研究搜索网络失败或超时") from exc
            raise RuntimeError("免费企业研究回退搜索网络失败或超时") from exc

    def close(self) -> None:
        if self._owns_client:
            self.client.close()


def create_company_search_provider(
    tavily_api_key: str = "",
) -> CompanySearchProvider:
    normalized_key = tavily_api_key.strip()
    if normalized_key:
        return TavilyCompanySearchProvider(normalized_key)
    return PublicWebCompanySearchProvider()


class CompanyResearchExecutionService:
    """Execute one sourced search task while preserving verification gates."""

    def __init__(
        self,
        repository: CareerRepository,
        search_provider: CompanySearchProvider | None = None,
    ) -> None:
        self.repository = repository
        self.research = CompanyResearchService(repository)
        self.search_provider = search_provider

    @staticmethod
    def _task(
        *,
        opportunity_id: str,
        company_name: str,
        category: str,
        query: str,
        scope: str,
    ) -> dict[str, object]:
        material = "|".join(
            (
                opportunity_id,
                category,
                query,
                scope,
            )
        )
        return {
            "taskId": (
                "company_research_task_"
                + sha256(material.encode("utf-8")).hexdigest()[:20]
            ),
            "opportunityId": opportunity_id,
            "companyName": company_name,
            "category": category,
            "query": query,
            "scope": scope,
        }

    def preview_next(self) -> dict[str, object]:
        plan = self.research.build_next_company_plan()
        selected = plan.get("selected")
        if not isinstance(selected, dict):
            return {
                "status": "complete",
                "task": None,
                "plan": plan,
            }
        company = selected.get("company", {})
        company_name = (
            str(company.get("companyName", ""))
            if isinstance(company, dict)
            else ""
        )
        anchor_id = (
            str(company.get("anchorOpportunityId", ""))
            if isinstance(company, dict)
            else ""
        )

        candidates: list[dict[str, object]] = []
        company_research = selected.get("companyResearch", {})
        if isinstance(company_research, dict):
            categories = company_research.get("missingCategories", [])
            queries = company_research.get("queries", [])
            if isinstance(categories, list) and isinstance(queries, list):
                candidates.extend(
                    self._task(
                        opportunity_id=anchor_id,
                        company_name=company_name,
                        category=str(category),
                        query=str(query),
                        scope="company",
                    )
                    for category, query in zip(categories, queries)
                )
        job_research = selected.get("jobResearch", [])
        if isinstance(job_research, list):
            for job in job_research:
                if not isinstance(job, dict):
                    continue
                categories = job.get("missingCategories", [])
                queries = job.get("queries", [])
                if not isinstance(categories, list) or not isinstance(
                    queries,
                    list,
                ):
                    continue
                candidates.extend(
                    self._task(
                        opportunity_id=str(job.get("opportunityId", "")),
                        company_name=company_name,
                        category=str(category),
                        query=str(query),
                        scope="job",
                    )
                    for category, query in zip(categories, queries)
                )

        needs_verification: list[dict[str, object]] = []
        for task in candidates:
            opportunity_id = str(task["opportunityId"])
            category = str(task["category"])
            existing = [
                item
                for item in self.repository.list_research_evidence_context(
                    opportunity_id
                )
                if item.category == category
            ]
            if not existing:
                return {
                    "status": "ready",
                    "task": task,
                    "plan": plan,
                }
            needs_verification.append(
                {
                    **task,
                    "evidenceIds": [
                        item.evidence_id for item in existing
                    ],
                    "reason": (
                        "已有搜索证据，但仍未达到已核实事实门槛；"
                        "禁止重复搜索冒充核实"
                    ),
                }
            )
        return {
            "status": (
                "manual_verification_required"
                if needs_verification
                else "complete"
            ),
            "task": None,
            "verificationTasks": needs_verification,
            "plan": plan,
        }

    def preview_for(
        self,
        opportunity_id: str,
        *,
        phase: str,
    ) -> dict[str, object]:
        """Preview the next bounded task for one user-selected research phase."""

        phase_plan = self.research.build_phase_plan(
            opportunity_id,
            phase=phase,
        )
        tasks = phase_plan.get("tasks", [])
        if isinstance(tasks, list) and tasks:
            first = tasks[0]
            if not isinstance(first, dict):
                raise RuntimeError("企业调研阶段任务结构无效")
            task = self._task(
                opportunity_id=opportunity_id,
                company_name=str(phase_plan["companyName"]),
                category=str(first["category"]),
                query=str(first["query"]),
                scope=str(first["scope"]),
            )
            task["phase"] = phase_plan["phase"]
            task["phaseLabel"] = phase_plan["phaseLabel"]
            return {"status": "ready", "task": task, "phasePlan": phase_plan}
        verification = phase_plan.get("needsVerificationCategories", [])
        return {
            "status": (
                "manual_verification_required"
                if isinstance(verification, list) and verification
                else "complete"
            ),
            "task": None,
            "phasePlan": phase_plan,
        }

    def execute_next(
        self,
        *,
        maximum_results: int = 5,
    ) -> dict[str, object]:
        preview = self.preview_next()
        if preview["status"] != "ready":
            return preview
        if self.search_provider is None:
            raise RuntimeError("尚未配置企业研究搜索提供方")
        task = preview["task"]
        if not isinstance(task, dict):
            raise RuntimeError("企业研究任务结构无效")
        return self._execute_task(task, maximum_results=maximum_results)

    def execute_for(
        self,
        opportunity_id: str,
        *,
        phase: str,
        maximum_results: int = 5,
    ) -> dict[str, object]:
        preview = self.preview_for(opportunity_id, phase=phase)
        if preview["status"] != "ready":
            return preview
        if self.search_provider is None:
            raise RuntimeError("尚未配置企业研究搜索提供方")
        task = preview["task"]
        if not isinstance(task, dict):
            raise RuntimeError("企业研究任务结构无效")
        result = self._execute_task(task, maximum_results=maximum_results)
        result["phasePlanBefore"] = preview["phasePlan"]
        result["phasePlanAfter"] = self.research.build_phase_plan(
            opportunity_id,
            phase=phase,
        )
        return result

    def preview_policy_next(self, profile_id: str = "primary") -> dict[str, object]:
        """Select one task allowed by the user's persisted trigger strategy."""

        policy = self.repository.load_company_research_policy(profile_id)
        public_policy = policy.to_public_dict()
        if not policy.enabled or policy.strategy == "manual_only":
            return {
                "status": "disabled",
                "reason": "用户未开启自动企业调研",
                "policy": public_policy,
                "task": None,
            }
        candidates: list[tuple[int, int, str, str]] = []
        for opportunity in self.repository.list_opportunities():
            replied = bool(
                opportunity.recruiter_reply_count > 0
                or opportunity.recruiter_last_reply_at
            )
            if replied:
                phase = "deep"
                trigger_priority = 2
            elif policy.strategy == "light_all_then_deep_on_reply":
                phase = "initial"
                trigger_priority = 1
            else:
                continue
            assessment = self.repository.get_assessment(
                opportunity.opportunity_id
            )
            score = assessment.total_score if assessment is not None else 0
            candidates.append(
                (
                    trigger_priority,
                    score,
                    opportunity.updated_at,
                    f"{opportunity.opportunity_id}|{phase}",
                )
            )
        candidates.sort(reverse=True)
        verification_required: list[dict[str, object]] = []
        for _, _, _, material in candidates:
            opportunity_id, phase = material.rsplit("|", 1)
            preview = self.preview_for(opportunity_id, phase=phase)
            if preview["status"] == "ready":
                return {**preview, "policy": public_policy}
            if preview["status"] == "manual_verification_required":
                verification_required.append(
                    {
                        "opportunityId": opportunity_id,
                        "phase": phase,
                        "phasePlan": preview.get("phasePlan"),
                    }
                )
        return {
            "status": (
                "manual_verification_required"
                if verification_required
                else "complete"
            ),
            "task": None,
            "policy": public_policy,
            "verificationTasks": verification_required,
        }

    def execute_policy_next(
        self,
        *,
        profile_id: str = "primary",
        maximum_results: int = 5,
    ) -> dict[str, object]:
        preview = self.preview_policy_next(profile_id)
        if preview["status"] != "ready":
            return preview
        task = preview.get("task")
        if not isinstance(task, dict):
            raise RuntimeError("企业调研策略任务结构无效")
        result = self._execute_task(task, maximum_results=maximum_results)
        result["policy"] = preview["policy"]
        result["phasePlanAfter"] = self.research.build_phase_plan(
            str(task["opportunityId"]),
            phase=str(task["phase"]),
        )
        return result

    def _execute_task(
        self,
        task: dict[str, object],
        *,
        maximum_results: int,
    ) -> dict[str, object]:
        if self.search_provider is None:
            raise RuntimeError("尚未配置企业研究搜索提供方")
        opportunity_id = str(task["opportunityId"])
        company_name = str(task["companyName"])
        query = str(task["query"])
        category = str(task["category"])
        self.repository.add_event(
            opportunity_id,
            "company_research_search_started",
            f"{category}｜{query}",
        )
        try:
            results = self.search_provider.search(
                query,
                maximum_results=maximum_results,
            )
            if not results:
                raise RuntimeError("企业研究搜索没有返回可引用结果")
            recorded: list[dict[str, object]] = []
            skipped_irrelevant: list[dict[str, str]] = []
            for result in results:
                if not _result_matches_company(company_name, result):
                    skipped_irrelevant.append(
                        {"title": result.title, "url": result.url}
                    )
                    continue
                confidence = max(
                    45,
                    min(70, round(45 + result.score * 25)),
                )
                source_type, source_tier = _source_profile(result.url)
                saved = self.research.record(
                    opportunity_id=opportunity_id,
                    category=category,
                    source_url=result.url,
                    source_title=result.title,
                    summary=result.content[:900],
                    source_excerpt=result.content[:1000],
                    confidence=confidence,
                    stance="neutral",
                    claim_type="reported_claim",
                    source_type=source_type,
                    source_tier=source_tier,
                    published_at=result.published_at,
                    scope=str(task["scope"]),
                )
                evidence = saved.get("evidence")
                if isinstance(evidence, dict):
                    recorded.append(evidence)
            if not recorded:
                raise RuntimeError(
                    "企业研究搜索结果未能匹配目标公司实体，未保存证据"
                )
            if skipped_irrelevant:
                self.repository.add_event(
                    opportunity_id,
                    "company_research_irrelevant_results_skipped",
                    (
                        f"{category}｜跳过{len(skipped_irrelevant)}条"
                        "未命中公司实体的搜索结果"
                    ),
                )
            self.repository.add_event(
                opportunity_id,
                "company_research_search_completed",
                (
                    f"{category}｜保存{len(recorded)}条带来源的搜索证据；"
                    "仍需核实后才能升级为事实"
                ),
            )
            return {
                "status": "completed",
                "task": task,
                "recordedEvidence": recorded,
                "searchResults": [asdict(item) for item in results],
                "skippedIrrelevantResults": skipped_irrelevant,
                "verificationRequired": True,
            }
        except Exception as exc:
            self.repository.add_event(
                opportunity_id,
                "company_research_search_failed",
                f"{category}｜{str(exc)[:500]}",
            )
            raise
