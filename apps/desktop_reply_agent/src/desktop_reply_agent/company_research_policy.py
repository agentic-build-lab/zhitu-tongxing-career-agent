from __future__ import annotations

from dataclasses import dataclass
from typing import Any


COMPANY_RESEARCH_POLICY_CONTRACT = "candidate_company_research_policy_v1"

RESEARCH_STRATEGIES = frozenset(
    {
        "light_all_then_deep_on_reply",
        "reply_then_deep",
        "manual_only",
    }
)

INITIAL_RESEARCH_CATEGORIES = (
    "company_overview",
    "current_products",
    "industry_outlook",
    "role_responsibilities",
    "role_business_connection",
    "employment_relationship",
)

DEEP_RESEARCH_CATEGORIES = (
    "company_stage",
    "current_products",
    "industry_outlook",
    "capital_activity",
    "organization_stability",
    "salary_benefits",
    "salary_growth",
    "work_schedule",
    "employee_review",
    "interview_format",
    "written_test",
    "interview_difficulty",
    "interview_topics",
    "travel_requirements",
    "risk",
    "role_responsibilities",
    "role_business_connection",
    "employment_relationship",
)


@dataclass(frozen=True, slots=True)
class CompanyResearchPolicy:
    profile_id: str = "primary"
    version: int = 0
    enabled: bool = False
    strategy: str = "light_all_then_deep_on_reply"
    free_sources_only: bool = True
    updated_at: str = ""

    def validate(self) -> None:
        if not self.profile_id.strip() or len(self.profile_id.strip()) > 128:
            raise ValueError("企业调研策略档案标识无效")
        if self.version < 0:
            raise ValueError("企业调研策略版本无效")
        if self.strategy not in RESEARCH_STRATEGIES:
            raise ValueError("企业调研策略无效")
        if self.free_sources_only is not True:
            raise ValueError("当前版本不允许自动启用付费企业数据源")

    def to_public_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "contractVersion": COMPANY_RESEARCH_POLICY_CONTRACT,
            "profileId": self.profile_id,
            "version": self.version,
            "enabled": self.enabled,
            "strategy": self.strategy,
            "freeSourcesOnly": True,
            "updatedAt": self.updated_at,
            "initialResearch": {
                "label": "初步调研",
                "purpose": "只了解公司方向、当前产品、行业位置和岗位联系，用于简历与首句沟通。",
                "topics": list(INITIAL_RESEARCH_CATEGORIES),
                "automaticTrigger": (
                    "发现岗位后"
                    if self.enabled
                    and self.strategy == "light_all_then_deep_on_reply"
                    else "不自动执行"
                ),
            },
            "deepResearch": {
                "label": "深度调研",
                "purpose": "在招聘者明确回复后核查口碑、薪资成长、笔面试、经营与司法风险、资本动态。",
                "topics": list(DEEP_RESEARCH_CATEGORIES),
                "automaticTrigger": (
                    "招聘者明确回复后"
                    if self.enabled and self.strategy != "manual_only"
                    else "不自动执行"
                ),
            },
            "guardrails": {
                "paidProviderAutoUse": False,
                "negativeClaimNeedsCrossCheck": True,
                "searchSnippetIsReportedClaim": True,
                "candidateNameIncludedInQuery": False,
            },
        }


def policy_from_storage(payload: dict[str, Any] | None) -> CompanyResearchPolicy:
    source = payload or {}
    policy = CompanyResearchPolicy(
        profile_id=str(source.get("profile_id", "primary")).strip() or "primary",
        version=int(source.get("version", 0)),
        enabled=source.get("enabled", False) is True,
        strategy=str(
            source.get("strategy", "light_all_then_deep_on_reply")
        ).strip(),
        free_sources_only=True,
        updated_at=str(source.get("updated_at", "")).strip(),
    )
    policy.validate()
    return policy
