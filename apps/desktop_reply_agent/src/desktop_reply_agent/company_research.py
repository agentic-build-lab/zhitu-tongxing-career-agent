from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
from urllib.parse import urlparse

from .candidate_evidence import CandidateEvidenceService
from .career_analysis import analyze_opportunity, infer_employment_type
from .career_models import (
    ApplicationStatus,
    CompanyResearchEvidence,
    JobOpportunity,
    company_scope_key,
    stable_company_scope_key,
)
from .career_store import CareerRepository
from .company_research_policy import (
    DEEP_RESEARCH_CATEGORIES,
    INITIAL_RESEARCH_CATEGORIES,
)


RESEARCH_CATEGORIES = (
    "company_overview",
    "current_products",
    "company_stage",
    "industry_outlook",
    "capital_activity",
    "organization_stability",
    "work_schedule",
    "salary_benefits",
    "salary_growth",
    "travel_requirements",
    "interview_format",
    "written_test",
    "interview_difficulty",
    "interview_topics",
    "role_responsibilities",
    "employee_review",
    "risk",
    "employment_relationship",
    "role_business_connection",
)

AUTO_RESEARCH_PRIORITY = (
    "company_overview",
    "current_products",
    "role_responsibilities",
    "salary_benefits",
    "interview_difficulty",
    "interview_format",
    "written_test",
    "interview_topics",
    "company_stage",
    "industry_outlook",
    "capital_activity",
    "organization_stability",
    "salary_growth",
    "risk",
    "work_schedule",
    "employee_review",
    "travel_requirements",
    "employment_relationship",
    "role_business_connection",
)

COMPANY_RESEARCH_PRIORITY = (
    "company_overview",
    "company_stage",
    "current_products",
    "industry_outlook",
    "capital_activity",
    "organization_stability",
    "risk",
    "employee_review",
    "work_schedule",
)

JOB_RESEARCH_PRIORITY = (
    "role_responsibilities",
    "salary_benefits",
    "salary_growth",
    "interview_difficulty",
    "interview_format",
    "written_test",
    "interview_topics",
    "travel_requirements",
    "role_business_connection",
    "employment_relationship",
)

MIN_ROLE_RESPONSIBILITY_CONFIDENCE = 70
VERIFIED_CORE_RESEARCH_CATEGORIES = frozenset(
    {"company_stage", "industry_outlook", "risk"}
)

CATEGORY_LABELS = {
    "company_overview": "公司与业务",
    "current_products": "当前产品与项目",
    "company_stage": "公司阶段与融资",
    "industry_outlook": "行业与发展前景",
    "capital_activity": "资本与投资动态",
    "organization_stability": "组织与招聘稳定性",
    "work_schedule": "工作时长与作息",
    "salary_benefits": "薪资福利",
    "salary_growth": "薪资与晋升空间",
    "travel_requirements": "出差要求",
    "interview_format": "面试形式与轮次",
    "written_test": "笔试形式",
    "interview_difficulty": "面试难度",
    "interview_topics": "面试重点",
    "role_responsibilities": "实际工作内容",
    "employee_review": "员工评价",
    "risk": "风险与负面信息",
    "employment_relationship": "招聘与用工关系",
    "role_business_connection": "岗位与公司业务联系",
}


def _covers_research_gap(evidence: CompanyResearchEvidence) -> bool:
    if evidence.category == "role_responsibilities":
        return evidence.confidence >= MIN_ROLE_RESPONSIBILITY_CONFIDENCE
    return True


def _decision_ready_research(evidence: CompanyResearchEvidence) -> bool:
    if evidence.category in VERIFIED_CORE_RESEARCH_CATEGORIES:
        return evidence.claim_type == "verified_fact" and evidence.confidence >= 60
    return _covers_research_gap(evidence)


def _evidence_source_family(evidence: CompanyResearchEvidence) -> str:
    host = (urlparse(evidence.source_url).hostname or "").casefold()
    return host[4:] if host.startswith("www.") else host


def _category_decision_ready(
    category: str,
    evidence: list[CompanyResearchEvidence],
) -> bool:
    items = [item for item in evidence if item.category == category]
    if not items:
        return False
    if category == "role_responsibilities":
        return any(_covers_research_gap(item) for item in items)
    verified = [
        item
        for item in items
        if item.claim_type == "verified_fact" and item.confidence >= 60
    ]
    if verified:
        return True
    source_families = {
        _evidence_source_family(item)
        for item in items
        if _evidence_source_family(item)
    }
    if category == "risk":
        # Several search snippets still cannot prove that a risk exists or is
        # absent. Risk stays explicitly unverified until an official record or
        # reviewed evidence is stored.
        return False
    if category in {
        "company_stage",
        "industry_outlook",
        "employment_relationship",
    }:
        return len(source_families) >= 2 and max(
            item.confidence for item in items
        ) >= 55
    return any(_covers_research_gap(item) for item in items)


def _decision_ready_categories(
    evidence: list[CompanyResearchEvidence],
) -> set[str]:
    return {
        category
        for category in {item.category for item in evidence}
        if _category_decision_ready(category, evidence)
    }

FIELD_BY_CATEGORY = {
    "company_stage": "company_stage",
    "industry_outlook": "industry_outlook",
    "work_schedule": "work_schedule",
    "interview_format": "interview_format",
    "written_test": "written_test",
    "interview_difficulty": "interview_difficulty",
    "interview_topics": "interview_topics",
    "role_responsibilities": "role_responsibilities",
}


def _append_unique(existing: str, value: str) -> str:
    normalized = value.strip()
    lines = [line.strip() for line in existing.splitlines() if line.strip()]
    if normalized and normalized not in lines:
        lines.append(normalized)
    return "\n".join(lines)


def _remove_exact_lines(existing: str, values: list[str]) -> str:
    removed = {value.strip() for value in values if value.strip()}
    return "\n".join(
        line.strip()
        for line in existing.splitlines()
        if line.strip() and line.strip() not in removed
    )


def _research_note(evidence: CompanyResearchEvidence) -> str:
    return (
        f"[{CATEGORY_LABELS[evidence.category]}｜{evidence.stance}｜"
        f"可信度{evidence.confidence}%｜{evidence.claim_type}] {evidence.summary}"
    )


def _validate_source_url(source_url: str) -> str:
    normalized = source_url.strip()
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("企业研究来源必须是有效的HTTP或HTTPS链接")
    return normalized


def format_candidate_brief_for_model(brief: dict[str, object]) -> str:
    """Render research evidence as bounded, attributable model context."""
    lines = [
        "[公司与岗位研究证据]",
        f"公司：{brief.get('companyName', '')}",
        f"岗位：{brief.get('jobTitle', '')}",
    ]
    for label, key in (("公司", "companyEvidence"), ("岗位", "jobEvidence")):
        evidence = brief.get(key, [])
        if not isinstance(evidence, list):
            continue
        for item in evidence[:12]:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"- [{item.get('citationKey', 'E-UNKNOWN')}] "
                f"{label}/{item.get('category', 'unknown')}｜"
                f"{item.get('claimType', 'unknown')}｜"
                f"{item.get('sourceTier', 'unknown')}｜"
                f"可信度{item.get('confidence', 0)}：{item.get('summary', '')}｜"
                f"{item.get('sourceTitle', '')}｜{item.get('sourceUrl', '')}"
            )
    unknown = brief.get("unknownCategories", [])
    if isinstance(unknown, list) and unknown:
        lines.append("仍未知，需向HR确认：" + "、".join(str(item) for item in unknown))
    requirements = brief.get("jobRequirements", [])
    if isinstance(requirements, list) and requirements:
        lines.append("[岗位结构化要求]")
        for item in requirements[:30]:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"- {item.get('category', 'other')}/"
                f"{item.get('importance', 'unknown')}："
                f"{item.get('canonical_name', '')}｜"
                f"{item.get('requirement_text', '')}"
            )
    rules = brief.get("modelRules", [])
    if isinstance(rules, list):
        lines.extend(f"沟通规则：{item}" for item in rules)
    return "\n".join(line for line in lines if line.strip())


class CompanyResearchService:
    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def build_plan(self, opportunity_id: str) -> dict[str, object]:
        opportunity = self._opportunity(opportunity_id)
        assessment = self.repository.get_assessment(opportunity_id)
        evidence = self.repository.list_research_evidence_context(opportunity_id)
        covered = {item.category for item in evidence if _covers_research_gap(item)}
        decision_ready = _decision_ready_categories(evidence)
        recommended = [
            category
            for category in RESEARCH_CATEGORIES
            if category not in (
                decision_ready
                if category in VERIFIED_CORE_RESEARCH_CATEGORIES
                else covered
            )
        ]
        return {
            "opportunityId": opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "status": opportunity.status.value,
            "evidenceCount": len(evidence),
            "coveredCategories": sorted(covered),
            "collectedCategories": sorted(covered),
            "decisionReadyCategories": sorted(decision_ready),
            "missingVerifiedCoreCategories": sorted(
                VERIFIED_CORE_RESEARCH_CATEGORIES - decision_ready
            ),
            "recommendedCategories": recommended,
            "researchGaps": assessment.research_gaps if assessment else [],
            "queries": assessment.research_queries if assessment else [],
            "sourcePolicy": {
                "prefer": ["公司官网", "监管或政府公开信息", "招聘官网", "可信新闻与行业媒体"],
                "crossCheck": ["员工评价", "面经", "社交平台讨论"],
                "rule": "事实与评价分开记录；负面结论至少交叉核实，无法确认时标记不确定。",
            },
        }

    def build_phase_plan(
        self,
        opportunity_id: str,
        *,
        phase: str,
    ) -> dict[str, object]:
        """Build a bounded light or deep plan for one concrete job."""

        normalized_phase = phase.strip()
        if normalized_phase not in {"initial", "deep"}:
            raise ValueError("企业调研阶段必须是initial或deep")
        opportunity = self._opportunity(opportunity_id)
        categories = (
            INITIAL_RESEARCH_CATEGORIES
            if normalized_phase == "initial"
            else DEEP_RESEARCH_CATEGORIES
        )
        evidence = self.repository.list_research_evidence_context(opportunity_id)
        collected = {item.category for item in evidence if _covers_research_gap(item)}
        decision_ready = _decision_ready_categories(evidence)
        query_map = self._queries(opportunity)
        missing = [category for category in categories if category not in collected]
        unverified = [
            category
            for category in categories
            if category in collected and category not in decision_ready
        ]
        recruiter_replied = bool(
            opportunity.recruiter_reply_count > 0
            or opportunity.recruiter_last_reply_at
        )
        eligible = normalized_phase == "initial" or recruiter_replied
        return {
            "contractVersion": "company_research_phase_plan_v1",
            "phase": normalized_phase,
            "phaseLabel": "初步调研" if normalized_phase == "initial" else "深度调研",
            "opportunityId": opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "recruiterReplyObserved": recruiter_replied,
            "recruiterLastReplyAt": opportunity.recruiter_last_reply_at,
            "eligibleForAutomaticRun": eligible,
            "eligibilityReason": (
                "发现岗位后即可执行"
                if normalized_phase == "initial"
                else "已观察到招聘者回复"
                if recruiter_replied
                else "等待招聘者明确回复；用户仍可手动提前执行"
            ),
            "categories": list(categories),
            "collectedCategories": [
                category for category in categories if category in collected
            ],
            "decisionReadyCategories": [
                category for category in categories if category in decision_ready
            ],
            "missingCategories": missing,
            "needsVerificationCategories": unverified,
            "tasks": [
                {
                    "category": category,
                    "label": CATEGORY_LABELS[category],
                    "query": query_map[category],
                    "scope": (
                        "company"
                        if category in COMPANY_RESEARCH_PRIORITY
                        else "job"
                    ),
                }
                for category in missing
            ],
            "progress": {
                "collected": len(categories) - len(missing),
                "total": len(categories),
                "percent": round(
                    (len(categories) - len(missing)) / len(categories) * 100
                ),
            },
            "evidenceRules": {
                "searchSnippetIsReportedClaim": True,
                "negativeClaimNeedsCrossCheck": True,
                "unknownMustRemainUnknown": True,
                "paidProviderAutoUse": False,
            },
        }
    @staticmethod
    def _queries(opportunity: JobOpportunity) -> dict[str, str]:
        company = opportunity.company_name
        role = opportunity.job_title
        return {
            "company_overview": f"{company} 官网 主营业务 产品 客户",
            "current_products": f"{company} 官网 当前产品 服务 项目 最新动态",
            "company_stage": f"{company} 融资 上市 财报 经营情况",
            "industry_outlook": f"{company} 业务 前景 客户 产品 竞争",
            "capital_activity": (
                f"{company} 投资机构 股东 融资 招股书 公告 研报 增持 减持"
            ),
            "organization_stability": (
                f"{company} 团队规模 招聘趋势 人员流动 裁员 组织调整"
            ),
            "risk": (
                f"{company} 劳动仲裁 劳动争议 开庭公告 裁判文书 "
                "被执行人 行政处罚 裁员 经营风险"
            ),
            "work_schedule": f"{company} 加班 工作强度 作息",
            "employee_review": f"{company} 在职员工 离职员工 评价 公司氛围 管理",
            "role_responsibilities": f"{company} {role} JD 岗位职责 任职要求",
            "salary_benefits": f"{company} {role} 薪资 待遇 年终奖",
            "salary_growth": (
                f"{company} {role} 调薪 晋升 职级 薪资上涨 发展空间"
            ),
            "interview_difficulty": f"{company} {role} 面试难度 面经",
            "interview_format": (
                f"{company} {role} 面试流程 几轮面试 线上面试 现场面试"
            ),
            "written_test": f"{company} {role} 笔试 机考 题目",
            "interview_topics": f"{company} {role} 面试题 技术问题",
            "travel_requirements": f"{company} {role} 出差 驻场",
            "employment_relationship": (
                f"{company} {role} 招聘主体 合同主体 社保 劳务派遣 "
                "人力资源服务 外包 许可证"
            ),
            "role_business_connection": (
                f"{company} {role} 业务 产品 团队 负责模块 工作价值"
            ),
        }

    def build_next_company_plan(self) -> dict[str, object]:
        """Select one company, research it once, then inspect its full-time jobs."""
        profile = self.repository.load_profile()
        grouped: dict[str, list[tuple[JobOpportunity, object]]] = {}
        for opportunity in self.repository.list_opportunities():
            if infer_employment_type(opportunity) != "全职":
                continue
            assessment = self.repository.get_assessment(opportunity.opportunity_id)
            if assessment is None:
                continue
            key = company_scope_key(opportunity)
            grouped.setdefault(key, []).append((opportunity, assessment))

        candidates: list[tuple[bool, int, str, dict[str, object]]] = []
        for company_key, jobs in grouped.items():
            ordered_jobs = sorted(
                jobs,
                key=lambda item: item[1].total_score,
                reverse=True,
            )
            all_evidence = [
                evidence
                for job, _ in ordered_jobs
                for evidence in self.repository.list_research_evidence_context(
                    job.opportunity_id
                )
            ]
            research_in_progress = bool(all_evidence)
            company_covered = {
                category
                for category in COMPANY_RESEARCH_PRIORITY
                if _category_decision_ready(category, all_evidence)
            }
            company_missing = [
                category
                for category in COMPANY_RESEARCH_PRIORITY
                if category not in company_covered
            ]
            job_tasks: list[dict[str, object]] = []
            for opportunity, assessment in ordered_jobs:
                covered = {
                    item.category
                    for item in self.repository.list_research_evidence_context(
                        opportunity.opportunity_id
                    )
                    if _covers_research_gap(item)
                }
                missing = [
                    category
                    for category in JOB_RESEARCH_PRIORITY
                    if category not in covered
                ]
                if not missing:
                    continue
                queries = self._queries(opportunity)
                job_tasks.append(
                    {
                        "opportunityId": opportunity.opportunity_id,
                        "jobTitle": opportunity.job_title,
                        "city": opportunity.city,
                        "salaryText": opportunity.salary_text,
                        "scoreBeforeResearch": assessment.total_score,
                        "missingCategories": missing,
                        "queries": [queries[category] for category in missing],
                    }
                )
            if not company_missing and not job_tasks:
                continue

            anchor, best_assessment = ordered_jobs[0]
            hard_constraints = sum(
                gap.startswith(("岗位明确", "岗位要求至少", "岗位类型为"))
                for gap in best_assessment.blocking_gaps
            )
            priority = int(
                best_assessment.total_score
                + min(18, len(company_missing) * 3)
                + min(14, len(job_tasks) * 3)
                - hard_constraints * 15
            )
            cities = list(
                dict.fromkeys(job.city for job, _ in ordered_jobs if job.city)
            )
            preferred_city = bool(profile.preferred_cities) and any(
                preferred.casefold() in city.casefold()
                for preferred in profile.preferred_cities
                for city in cities
            )
            query_map = self._queries(anchor)
            candidates.append(
                (
                    research_in_progress,
                    priority,
                    company_key,
                    {
                        "company": {
                            "companyName": anchor.company_name,
                            "anchorOpportunityId": anchor.opportunity_id,
                            "companyScopeKey": company_key,
                            "stableIdentityVerified": bool(
                                stable_company_scope_key(anchor)
                            ),
                            "cities": cities,
                            "preferredCityMatch": preferred_city,
                            "fullTimeJobCount": len(ordered_jobs),
                            "bestCurrentScore": best_assessment.total_score,
                            "researchPriority": priority,
                            "researchInProgress": research_in_progress,
                        },
                        "companyResearch": {
                            "missingCategories": company_missing,
                            "queries": [
                                query_map[category] for category in company_missing
                            ],
                        },
                        "jobResearch": job_tasks,
                    },
                )
            )

        # Once a company has any saved evidence, finish its remaining company and
        # job tasks before opening a new company. This keeps research serial even
        # when an untouched company has a temporarily higher heuristic score.
        candidates.sort(
            key=lambda item: (item[0], item[1], item[2]),
            reverse=True,
        )
        selected = candidates[0][3] if candidates else None
        return {
            "selected": selected,
            "nextStep": (
                "先完成公司级研究，再顺序研究该公司岗位；完成后才选择下一家公司"
                if selected
                else "当前全职岗位研究已完成"
            ),
            "selectionPolicy": {
                "employmentType": "全职",
                "executionMode": "单公司串行",
                "companyFirst": True,
                "finishInProgressCompanyFirst": True,
                "cityMode": "北京软偏好，其他城市优质岗位保留",
                "companyPriorityCategories": list(COMPANY_RESEARCH_PRIORITY),
                "jobPriorityCategories": list(JOB_RESEARCH_PRIORITY),
                "hardConstraintPenalty": 15,
            },
        }

    def build_batch_plan(self, limit: int = 5) -> dict[str, object]:
        """Compatibility alias; company research is intentionally serial now."""
        _ = limit
        return self.build_next_company_plan()

    def build_candidate_brief(self, opportunity_id: str) -> dict[str, object]:
        """Build the evidence packet consumed by drafting and reply models."""
        opportunity = self._opportunity(opportunity_id)
        assessment = self.repository.get_assessment(opportunity_id)
        contextual_evidence = self.repository.list_research_evidence_context(
            opportunity_id
        )
        company_evidence = [
            item
            for item in contextual_evidence
            if item.category in COMPANY_RESEARCH_PRIORITY
            and (
                item.scope == "company"
                or item.opportunity_id == opportunity_id
            )
        ]
        job_evidence = [
            item
            for item in contextual_evidence
            if item.opportunity_id == opportunity_id
            and item.category in JOB_RESEARCH_PRIORITY
        ]

        def payload(items: list[CompanyResearchEvidence]) -> list[dict[str, object]]:
            unique = {(item.category, item.summary): item for item in items}
            return [
                {
                    "category": item.category,
                    "summary": item.summary,
                    "confidence": item.confidence,
                    "stance": item.stance,
                    "claimType": item.claim_type,
                    "sourceType": item.source_type,
                    "sourceTier": item.source_tier,
                    "publishedAt": item.published_at,
                    "sourceExcerpt": item.source_excerpt,
                    "scope": item.scope,
                    "citationKey": item.citation_key,
                    "sourceTitle": item.source_title,
                    "sourceUrl": item.source_url,
                    "evidenceId": item.evidence_id,
                }
                for item in sorted(
                    unique.values(),
                    key=lambda value: (value.category, -value.confidence),
                )
            ]

        covered = _decision_ready_categories(company_evidence + job_evidence)
        return {
            "opportunityId": opportunity_id,
            "companyName": opportunity.company_name,
            "jobTitle": opportunity.job_title,
            "companyEvidence": payload(company_evidence),
            "jobEvidence": payload(job_evidence),
            "jobRequirements": [
                asdict(item)
                for item in self.repository.list_job_requirements(opportunity_id)
            ],
            "assessment": assessment.to_dict() if assessment else None,
            "unknownCategories": [
                category for category in AUTO_RESEARCH_PRIORITY if category not in covered
            ],
            "modelRules": [
                "首轮沟通和后续回复必须优先使用已记录证据",
                "未知项应向HR确认，不得写成事实",
                "负面信息用于决定是否投递，不应在首轮消息中无目的攻击公司",
                "不得把候选人的计划或短期补齐项说成已经具备的经验",
            ],
        }

    def record(
        self,
        *,
        opportunity_id: str,
        category: str,
        source_url: str,
        source_title: str,
        summary: str,
        confidence: int = 70,
        stance: str = "neutral",
        claim_type: str = "reported_claim",
        source_type: str = "public_web",
        source_tier: str = "secondary",
        published_at: str = "",
        source_excerpt: str = "",
        scope: str = "",
    ) -> dict[str, object]:
        opportunity = self._opportunity(opportunity_id)
        normalized_category = category.strip()
        if normalized_category not in RESEARCH_CATEGORIES:
            raise ValueError("不支持的企业研究分类")
        normalized_url = _validate_source_url(source_url)
        normalized_title = source_title.strip()
        normalized_summary = " ".join(summary.split())
        if len(normalized_title) > 200:
            raise ValueError("来源标题不能超过200字")
        if len(normalized_summary) > 1200:
            raise ValueError("研究摘要不能超过1200字")
        normalized_excerpt = " ".join(source_excerpt.split())
        if len(normalized_excerpt) > 1000:
            raise ValueError("来源原文摘录不能超过1000字")
        requested_scope = scope.strip() or (
            "company" if normalized_category in COMPANY_RESEARCH_PRIORITY else "job"
        )
        if requested_scope not in {"company", "job"}:
            raise ValueError("研究证据作用域必须为company或job")
        stable_scope_key = stable_company_scope_key(opportunity)
        normalized_scope = (
            "company"
            if requested_scope == "company" and stable_scope_key
            else "job"
        )
        company_key = stable_scope_key if normalized_scope == "company" else ""
        content_material = "|".join(
            (
                normalized_category,
                normalized_url,
                normalized_title,
                normalized_summary,
                normalized_excerpt,
                str(confidence),
                stance.strip(),
                claim_type.strip(),
                source_type.strip(),
                source_tier.strip(),
                published_at.strip(),
            )
        )
        content_hash = sha256(content_material.encode("utf-8")).hexdigest()
        contextual_evidence = self.repository.list_research_evidence_context(
            opportunity_id
        )
        existing_same = next(
            (
                item
                for item in contextual_evidence
                if item.category == normalized_category
                and item.source_url == normalized_url
                and item.scope == normalized_scope
                and item.content_hash == content_hash
                and (
                    item.company_key == company_key
                    if normalized_scope == "company"
                    else item.opportunity_id == opportunity_id
                )
            ),
            None,
        )
        previous_versions = [
            item
            for item in contextual_evidence
            if item.category == normalized_category
            and item.source_url == normalized_url
            and item.scope == normalized_scope
            and item.content_hash != content_hash
        ]
        previous_versions.sort(key=lambda item: item.captured_at, reverse=True)
        evidence_scope_key = company_key if normalized_scope == "company" else opportunity_id
        material = "|".join(
            (evidence_scope_key, normalized_scope, content_hash)
        )
        evidence = existing_same or CompanyResearchEvidence(
            evidence_id=f"evidence_{sha256(material.encode('utf-8')).hexdigest()[:20]}",
            opportunity_id=opportunity_id,
            category=normalized_category,
            source_url=normalized_url,
            source_title=normalized_title,
            summary=normalized_summary,
            confidence=confidence,
            stance=stance,
            claim_type=claim_type.strip(),
            source_type=source_type.strip(),
            source_tier=source_tier.strip(),
            published_at=published_at.strip(),
            source_excerpt=normalized_excerpt,
            content_hash=content_hash,
            scope=normalized_scope,
            company_key=company_key,
            citation_key=f"E-{content_hash[:10].upper()}",
            supersedes_evidence_id=(
                previous_versions[0].evidence_id if previous_versions else ""
            ),
        )
        evidence.validate()
        if existing_same is None:
            self.repository.save_research_evidence(evidence)
        profile = self.repository.load_profile()
        settings = self.repository.load_scoring_settings()
        candidate_evidence = CandidateEvidenceService(
            self.repository
        ).confirmed_snapshot(purpose="analysis")
        targets = [opportunity]
        if normalized_scope == "company":
            targets = [
                item
                for item in self.repository.list_opportunities()
                if stable_company_scope_key(item) == company_key
            ]
        assessments = {}
        for target in targets:
            for previous in previous_versions:
                self._remove_from_opportunity(target, previous)
            self._apply_to_opportunity(target, evidence)
            self.repository.upsert_opportunity(target)
            target_assessment = analyze_opportunity(
                profile,
                target,
                settings,
                candidate_evidence=candidate_evidence,
            )
            self.repository.save_assessment(target_assessment)
            assessments[target.opportunity_id] = target_assessment
        assessment = assessments[opportunity.opportunity_id]
        return {
            "evidence": asdict(evidence),
            "opportunity": opportunity.to_dict(),
            "assessment": assessment.to_dict(),
            "propagatedOpportunityIds": sorted(assessments),
        }

    def list_evidence(self, opportunity_id: str) -> list[dict[str, object]]:
        self._opportunity(opportunity_id)
        return [
            asdict(item)
            for item in self.repository.list_research_evidence_context(opportunity_id)
        ]

    def _opportunity(self, opportunity_id: str) -> JobOpportunity:
        opportunity = self.repository.get_opportunity(opportunity_id)
        if opportunity is None:
            raise ValueError("岗位不存在")
        return opportunity

    @staticmethod
    def _apply_to_opportunity(
        opportunity: JobOpportunity,
        evidence: CompanyResearchEvidence,
    ) -> None:
        target_field = FIELD_BY_CATEGORY.get(evidence.category)
        materialize_field = evidence.claim_type == "verified_fact" and not (
            evidence.category == "role_responsibilities"
            and evidence.confidence < MIN_ROLE_RESPONSIBILITY_CONFIDENCE
        )
        if target_field and materialize_field:
            current = str(getattr(opportunity, target_field))
            setattr(opportunity, target_field, _append_unique(current, evidence.summary))
        note = _research_note(evidence)
        if evidence.claim_type == "verified_fact":
            opportunity.company_notes = _append_unique(opportunity.company_notes, note)
        source = f"{evidence.source_title}: {evidence.source_url}"
        opportunity.research_sources = _append_unique(
            opportunity.research_sources,
            source,
        )
        if opportunity.status is ApplicationStatus.DISCOVERED:
            opportunity.status = ApplicationStatus.RESEARCHING

    @staticmethod
    def _remove_from_opportunity(
        opportunity: JobOpportunity,
        evidence: CompanyResearchEvidence,
    ) -> None:
        target_field = FIELD_BY_CATEGORY.get(evidence.category)
        if target_field:
            setattr(
                opportunity,
                target_field,
                _remove_exact_lines(
                    str(getattr(opportunity, target_field)),
                    [evidence.summary],
                ),
            )
        opportunity.company_notes = _remove_exact_lines(
            opportunity.company_notes,
            [_research_note(evidence)],
        )
        opportunity.research_sources = _remove_exact_lines(
            opportunity.research_sources,
            [f"{evidence.source_title}: {evidence.source_url}"],
        )
