from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Protocol
from uuid import uuid4

from .company_research_v2_models import (
    CompanyResearchEvidenceV2,
    CompanyResearchRun,
    DimensionState,
    RESEARCH_TOPIC_DIMENSIONS,
    ResearchDimension,
    ResearchTopic,
    SourceCategory,
    normalized_source_family,
    normalize_provider_identifier,
    sanitize_public_reference_url,
    semantic_fingerprint,
    utc_now_iso,
)


COMPANY_RESEARCH_SOURCE_MATRIX_CONTRACT_VERSION = "2.0"


_TOPIC_LABELS: dict[str, str] = {
    ResearchTopic.COMPANY_IDENTITY.value: "公司主体",
    ResearchTopic.COMPANY_BUSINESS.value: "公司与业务",
    ResearchTopic.PRODUCT_CUSTOMER.value: "产品与客户",
    ResearchTopic.INDUSTRY_COMPETITION.value: "行业与竞争",
    ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value: "公司阶段、融资与经营",
    ResearchTopic.MANAGEMENT_PUBLIC_DIRECTION.value: "管理团队公开方向",
    ResearchTopic.ORGANIZATION_STABILITY.value: "组织稳定性",
    ResearchTopic.RECRUITING_TEAM.value: "招聘团队",
    ResearchTopic.EMPLOYMENT_RELATIONSHIP.value: "招聘与用工关系",
    ResearchTopic.ROLE_BUSINESS_CONNECTION.value: "岗位与业务联系",
    ResearchTopic.WORK_CULTURE.value: "工作文化",
    ResearchTopic.EMPLOYEE_REVIEW.value: "员工评价",
    ResearchTopic.COMPENSATION_SCHEDULE.value: "薪酬与作息",
    ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value: "法律、经营与监管风险",
    ResearchTopic.ROLE_RESPONSIBILITIES.value: "岗位职责",
    ResearchTopic.INTERVIEW_WRITTEN_TEST.value: "面试与笔试",
}


_TOPIC_QUERY_TERMS: dict[str, str] = {
    ResearchTopic.COMPANY_IDENTITY.value: "法定全称 统一社会信用代码 官网 注册地址",
    ResearchTopic.COMPANY_BUSINESS.value: "主营业务 商业模式 收入来源",
    ResearchTopic.PRODUCT_CUSTOMER.value: "产品 服务 客户 案例",
    ResearchTopic.INDUSTRY_COMPETITION.value: "行业 竞争 对手 市场",
    ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value: "成立 融资 经营 发展阶段",
    ResearchTopic.MANAGEMENT_PUBLIC_DIRECTION.value: "管理团队 公开采访 战略方向",
    ResearchTopic.ORGANIZATION_STABILITY.value: "组织 调整 稳定性 招聘变化",
    ResearchTopic.RECRUITING_TEAM.value: "招聘 团队 岗位 部门",
    ResearchTopic.EMPLOYMENT_RELATIONSHIP.value: "招聘主体 合同主体 社保缴纳 用工关系 劳务派遣 人力资源服务 外包许可证",
    ResearchTopic.ROLE_BUSINESS_CONNECTION.value: "岗位 业务 产品 团队 负责模块 工作价值",
    ResearchTopic.WORK_CULTURE.value: "工作文化 协作 管理方式",
    ResearchTopic.EMPLOYEE_REVIEW.value: "员工评价 在职体验 离职体验",
    ResearchTopic.COMPENSATION_SCHEDULE.value: "薪酬 福利 作息 加班 出差",
    ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value: "诉讼 处罚 监管 经营异常 风险",
    ResearchTopic.ROLE_RESPONSIBILITIES.value: "岗位职责 技术栈 工作内容",
    ResearchTopic.INTERVIEW_WRITTEN_TEST.value: "面试 流程 笔试 作业 轮次",
}


@dataclass(frozen=True, slots=True)
class ResearchSourceDefinition:
    source_kind: str
    label: str
    source_category: str
    source_tier: str
    allowed_topics: tuple[str, ...]
    access_mode: str = "public_web"
    authorization_required: bool = False
    supplementary_only: bool = False
    can_support_verified_fact: bool = True

    def to_public_dict(self) -> dict[str, object]:
        return {
            "sourceKind": self.source_kind,
            "label": self.label,
            "sourceCategory": self.source_category,
            "sourceTier": self.source_tier,
            "allowedTopics": list(self.allowed_topics),
            "accessMode": self.access_mode,
            "authorizationRequired": self.authorization_required,
            "supplementaryOnly": self.supplementary_only,
            "canSupportVerifiedFact": self.can_support_verified_fact,
        }


DEFAULT_RESEARCH_SOURCES: tuple[ResearchSourceDefinition, ...] = (
    ResearchSourceDefinition(
        source_kind="government_registry",
        label="政府登记公示",
        source_category=SourceCategory.OFFICIAL_REGULATORY.value,
        source_tier="primary",
        allowed_topics=(
            ResearchTopic.COMPANY_IDENTITY.value,
            ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value,
            ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value,
            ResearchTopic.EMPLOYMENT_RELATIONSHIP.value,
        ),
    ),
    ResearchSourceDefinition(
        source_kind="regulatory_notice",
        label="监管与司法公开信息",
        source_category=SourceCategory.OFFICIAL_REGULATORY.value,
        source_tier="primary",
        allowed_topics=(
            ResearchTopic.COMPANY_IDENTITY.value,
            ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value,
            ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value,
            ResearchTopic.EMPLOYMENT_RELATIONSHIP.value,
        ),
    ),
    ResearchSourceDefinition(
        source_kind="company_official_site",
        label="公司官网与公开材料",
        source_category=SourceCategory.COMPANY_FIRST_PARTY.value,
        source_tier="primary",
        allowed_topics=(
            ResearchTopic.COMPANY_IDENTITY.value,
            ResearchTopic.COMPANY_BUSINESS.value,
            ResearchTopic.PRODUCT_CUSTOMER.value,
            ResearchTopic.INDUSTRY_COMPETITION.value,
            ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value,
            ResearchTopic.MANAGEMENT_PUBLIC_DIRECTION.value,
            ResearchTopic.ORGANIZATION_STABILITY.value,
            ResearchTopic.WORK_CULTURE.value,
            ResearchTopic.EMPLOYMENT_RELATIONSHIP.value,
            ResearchTopic.ROLE_BUSINESS_CONNECTION.value,
        ),
    ),
    ResearchSourceDefinition(
        source_kind="company_recruiting_site",
        label="公司官方招聘页面",
        source_category=SourceCategory.COMPANY_FIRST_PARTY.value,
        source_tier="primary",
        allowed_topics=(
            ResearchTopic.RECRUITING_TEAM.value,
            ResearchTopic.EMPLOYMENT_RELATIONSHIP.value,
            ResearchTopic.ROLE_BUSINESS_CONNECTION.value,
            ResearchTopic.WORK_CULTURE.value,
            ResearchTopic.COMPENSATION_SCHEDULE.value,
            ResearchTopic.ROLE_RESPONSIBILITIES.value,
            ResearchTopic.INTERVIEW_WRITTEN_TEST.value,
        ),
    ),
    ResearchSourceDefinition(
        source_kind="recruitment_job_page",
        label="招聘平台岗位页",
        source_category=SourceCategory.RECRUITMENT_PLATFORM.value,
        source_tier="secondary",
        allowed_topics=(
            ResearchTopic.RECRUITING_TEAM.value,
            ResearchTopic.EMPLOYMENT_RELATIONSHIP.value,
            ResearchTopic.ROLE_BUSINESS_CONNECTION.value,
            ResearchTopic.COMPENSATION_SCHEDULE.value,
            ResearchTopic.ROLE_RESPONSIBILITIES.value,
            ResearchTopic.INTERVIEW_WRITTEN_TEST.value,
        ),
    ),
    ResearchSourceDefinition(
        source_kind="original_news_reporting",
        label="权威媒体原创报道",
        source_category=SourceCategory.AUTHORITATIVE_NEWS_INDUSTRY.value,
        source_tier="secondary",
        allowed_topics=(
            ResearchTopic.COMPANY_BUSINESS.value,
            ResearchTopic.PRODUCT_CUSTOMER.value,
            ResearchTopic.INDUSTRY_COMPETITION.value,
            ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value,
            ResearchTopic.MANAGEMENT_PUBLIC_DIRECTION.value,
            ResearchTopic.ORGANIZATION_STABILITY.value,
            ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value,
            ResearchTopic.ROLE_BUSINESS_CONNECTION.value,
        ),
    ),
    ResearchSourceDefinition(
        source_kind="industry_report",
        label="行业研究与专业媒体",
        source_category=SourceCategory.AUTHORITATIVE_NEWS_INDUSTRY.value,
        source_tier="secondary",
        allowed_topics=(
            ResearchTopic.COMPANY_BUSINESS.value,
            ResearchTopic.PRODUCT_CUSTOMER.value,
            ResearchTopic.INDUSTRY_COMPETITION.value,
            ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value,
            ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value,
            ResearchTopic.ROLE_BUSINESS_CONNECTION.value,
        ),
    ),
    ResearchSourceDefinition(
        source_kind="employee_review",
        label="员工评价",
        source_category=SourceCategory.EMPLOYEE_REVIEW_INTERVIEW.value,
        source_tier="community",
        allowed_topics=(
            ResearchTopic.ORGANIZATION_STABILITY.value,
            ResearchTopic.RECRUITING_TEAM.value,
            ResearchTopic.EMPLOYMENT_RELATIONSHIP.value,
            ResearchTopic.WORK_CULTURE.value,
            ResearchTopic.EMPLOYEE_REVIEW.value,
            ResearchTopic.COMPENSATION_SCHEDULE.value,
        ),
        can_support_verified_fact=False,
    ),
    ResearchSourceDefinition(
        source_kind="interview_experience",
        label="候选人面经",
        source_category=SourceCategory.EMPLOYEE_REVIEW_INTERVIEW.value,
        source_tier="community",
        allowed_topics=(
            ResearchTopic.RECRUITING_TEAM.value,
            ResearchTopic.EMPLOYMENT_RELATIONSHIP.value,
            ResearchTopic.ROLE_BUSINESS_CONNECTION.value,
            ResearchTopic.EMPLOYEE_REVIEW.value,
            ResearchTopic.ROLE_RESPONSIBILITIES.value,
            ResearchTopic.INTERVIEW_WRITTEN_TEST.value,
        ),
        can_support_verified_fact=False,
    ),
    ResearchSourceDefinition(
        source_kind="commercial_registry_aggregator",
        label="授权商业工商聚合平台",
        source_category=SourceCategory.OFFICIAL_REGULATORY.value,
        source_tier="secondary",
        allowed_topics=(
            ResearchTopic.COMPANY_IDENTITY.value,
            ResearchTopic.COMPANY_STAGE_FINANCING_OPERATIONS.value,
            ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value,
            ResearchTopic.EMPLOYMENT_RELATIONSHIP.value,
        ),
        access_mode="user_authorized_session_or_api",
        authorization_required=True,
        supplementary_only=True,
    ),
    ResearchSourceDefinition(
        source_kind="qichacha_labor_arbitration_api",
        label="企查查劳动仲裁专用接口（1133/1134）",
        source_category=SourceCategory.OFFICIAL_REGULATORY.value,
        source_tier="secondary",
        allowed_topics=(
            ResearchTopic.LEGAL_OPERATIONAL_REGULATORY_RISK.value,
        ),
        access_mode="reviewed_paid_api",
        authorization_required=True,
        supplementary_only=True,
    ),
)


class CompanyResearchPlanningService:
    """Build auditable research plans; this service never performs a search."""

    def __init__(self, career_repository, *, sources: Iterable[ResearchSourceDefinition] = DEFAULT_RESEARCH_SOURCES) -> None:
        self.career_repository = career_repository
        self.research_repository = career_repository.company_research_v2()
        self._sources = tuple(sources)
        if not self._sources:
            raise ValueError("at least one research source definition is required")
        source_kinds = [item.source_kind for item in self._sources]
        if len(source_kinds) != len(set(source_kinds)):
            raise ValueError("research source kinds must be unique")

    def source_matrix(self) -> dict[str, object]:
        categories = {
            item.source_category for item in self._sources
        }
        return {
            "contractVersion": COMPANY_RESEARCH_SOURCE_MATRIX_CONTRACT_VERSION,
            "mode": "plan_only_no_network",
            "sources": [item.to_public_dict() for item in self._sources],
            "independentSourceCategories": sorted(categories),
            "policies": {
                "searchSummaryInitialClaimType": "reported_claim",
                "employeeReviewCanBecomeVerifiedFact": False,
                "commercialAggregatorCanBeSoleFactSource": False,
                "authorizationIsNeverInferred": True,
                "mirrorAndSameHostCountAsOneSourceFamily": True,
            },
        }

    def classify_source(
        self,
        source_kind: str,
        *,
        source_url: str = "",
    ) -> dict[str, object]:
        definition = next(
            (item for item in self._sources if item.source_kind == source_kind.strip()),
            None,
        )
        if definition is None:
            raise KeyError("source kind is not configured")
        payload = definition.to_public_dict()
        if source_url.strip():
            safe_url = sanitize_public_reference_url(source_url)
            payload.update(
                {
                    "sourceUrl": safe_url,
                    "sourceFamily": normalized_source_family(safe_url),
                }
            )
        return payload

    @staticmethod
    def _normalize_topics(requested_topics: Iterable[str] | None) -> list[str]:
        topics = (
            list(RESEARCH_TOPIC_DIMENSIONS)
            if requested_topics is None
            else list(dict.fromkeys(str(item).strip() for item in requested_topics))
        )
        if not topics or any(item not in RESEARCH_TOPIC_DIMENSIONS for item in topics):
            raise ValueError("requested_topics contains an invalid research topic")
        return topics

    @staticmethod
    def _priority(state: str, dimension: str) -> tuple[int, int]:
        state_rank = {
            DimensionState.CONFLICT.value: 0,
            DimensionState.STALE.value: 1,
            DimensionState.UNKNOWN.value: 2,
            DimensionState.REPORTED.value: 3,
            DimensionState.VERIFIED.value: 4,
        }.get(state, 2)
        critical_rank = (
            0
            if dimension
            in {
                ResearchDimension.IDENTITY.value,
                ResearchDimension.LEGAL_REGULATORY_RISK.value,
            }
            else 1
        )
        return state_rank, critical_rank

    @staticmethod
    def _query(entity, topic: str, source_kind: str) -> str:
        identity_terms = [f'"{entity.legal_name}"']
        identity_terms.extend(f'"{alias}"' for alias in entity.aliases[:2])
        if topic == ResearchTopic.COMPANY_IDENTITY.value:
            identity_terms.extend(entity.official_domains[:1])
            if entity.unified_social_credit_code:
                identity_terms.append(entity.unified_social_credit_code)
        return " ".join(
            [*identity_terms, _TOPIC_QUERY_TERMS[topic], source_kind]
        )[:1_000]

    def plan(
        self,
        entity_id: str,
        *,
        opportunity_id: str = "",
        requested_topics: Iterable[str] | None = None,
        authorized_source_kinds: Iterable[str] = (),
    ) -> dict[str, object]:
        entity = self.research_repository.get_entity(entity_id.strip())
        if entity is None:
            raise KeyError("company entity does not exist")
        topics = self._normalize_topics(requested_topics)
        authorized = {
            str(item).strip() for item in authorized_source_kinds if str(item).strip()
        }
        snapshot = self.research_repository.build_company_360_snapshot(
            entity.entity_id,
            persist=False,
        )
        states = {
            str(item["dimension"]): str(item["state"])
            for item in snapshot.payload["dimensions"]
        }
        ordered_topics = sorted(
            topics,
            key=lambda topic: (
                *self._priority(
                    states.get(
                        RESEARCH_TOPIC_DIMENSIONS[topic],
                        DimensionState.UNKNOWN.value,
                    ),
                    RESEARCH_TOPIC_DIMENSIONS[topic],
                ),
                list(RESEARCH_TOPIC_DIMENSIONS).index(topic),
            ),
        )
        entries: list[dict[str, object]] = []
        for topic in ordered_topics:
            dimension = RESEARCH_TOPIC_DIMENSIONS[topic]
            for source in self._sources:
                if topic not in source.allowed_topics:
                    continue
                available = (
                    not source.authorization_required
                    or source.source_kind in authorized
                )
                entries.append(
                    {
                        "researchTopic": topic,
                        "topicLabel": _TOPIC_LABELS[topic],
                        "dimension": dimension,
                        "currentState": states.get(
                            dimension, DimensionState.UNKNOWN.value
                        ),
                        "sourceKind": source.source_kind,
                        "sourceCategory": source.source_category,
                        "sourceTier": source.source_tier,
                        "query": self._query(entity, topic, source.source_kind),
                        "status": "planned" if available else "blocked_authorization",
                        "authorizationRequired": source.authorization_required,
                        "supplementaryOnly": source.supplementary_only,
                        "canSupportVerifiedFact": source.can_support_verified_fact,
                        "blockedReason": (
                            "explicit_source_authorization_required"
                            if not available
                            else ""
                        ),
                    }
                )
        return {
            "contractVersion": COMPANY_RESEARCH_SOURCE_MATRIX_CONTRACT_VERSION,
            "mode": "plan_only_no_network",
            "entity": {
                "entityId": entity.entity_id,
                "entityVersion": entity.version,
                "legalName": entity.legal_name,
                "verificationStatus": entity.verification_status,
                "stableIdentityKey": entity.stable_identity_key,
            },
            "opportunityId": opportunity_id.strip(),
            "requestedTopics": ordered_topics,
            "requestedDimensions": list(
                dict.fromkeys(RESEARCH_TOPIC_DIMENSIONS[item] for item in ordered_topics)
            ),
            "entries": entries,
            "plannedCount": sum(item["status"] == "planned" for item in entries),
            "blockedCount": sum(
                item["status"] == "blocked_authorization" for item in entries
            ),
            "executionPolicy": {
                "networkCallsPerformed": False,
                "externalWritesPerformed": False,
                "authorizationMustBeExplicit": True,
                "searchSummaryMustRemainReportedClaim": True,
                "criticalNegativeRequiresIndependentCategories": 2,
            },
        }

    def create_planned_run(
        self,
        entity_id: str,
        *,
        opportunity_id: str = "",
        requested_topics: Iterable[str] | None = None,
        authorized_source_kinds: Iterable[str] = (),
        run_id: str = "",
    ) -> CompanyResearchRun:
        plan = self.plan(
            entity_id,
            opportunity_id=opportunity_id,
            requested_topics=requested_topics,
            authorized_source_kinds=authorized_source_kinds,
        )
        planned_entries = [
            item for item in plan["entries"] if item["status"] == "planned"
        ]
        source_matrix = list(
            dict.fromkeys(str(item["sourceCategory"]) for item in planned_entries)
        )
        query_plan = [
            {
                "dimension": str(item["dimension"]),
                "research_topic": str(item["researchTopic"]),
                "source_category": str(item["sourceCategory"]),
                "source_kind": str(item["sourceKind"]),
                "authorization_state": "authorized_or_public",
                "query": str(item["query"]),
            }
            for item in planned_entries
        ]
        return self.research_repository.create_research_run(
            CompanyResearchRun(
                run_id=run_id.strip() or f"company_research_run_{uuid4().hex}",
                entity_id=entity_id.strip(),
                opportunity_id=opportunity_id.strip(),
                source_matrix=source_matrix,
                requested_dimensions=list(plan["requestedDimensions"]),
                query_plan=query_plan,
            )
        )


@dataclass(frozen=True, slots=True)
class ResearchCollectionRequest:
    run_id: str
    entity_id: str
    opportunity_id: str
    provider_id: str
    source_kind: str
    source_category: str
    source_tier: str
    dimension: str
    research_topic: str
    query: str


@dataclass(frozen=True, slots=True)
class ProviderEvidenceRecord:
    source_url: str
    source_title: str
    summary: str
    published_at: str = ""
    captured_at: str = field(default_factory=utc_now_iso)
    confidence: int = 50
    stance: str = "neutral"
    relation: str = "neutral"
    criticality: str = "normal"
    conclusion_id: str = ""
    contradiction_group_id: str = ""
    content_hash: str = ""
    excerpt: str = ""
    anonymous: bool = False
    record_kind: str = "source_document"


@dataclass(frozen=True, slots=True)
class ProviderCollectionResult:
    status: str
    records: tuple[ProviderEvidenceRecord, ...] = ()
    error_code: str = ""

    def validate(self) -> None:
        if self.status not in {
            "completed",
            "authorization_required",
            "verification_challenge",
            "blocked",
            "failed",
        }:
            raise ValueError("provider collection status is invalid")
        if self.status != "completed" and self.records:
            raise ValueError("blocked or failed provider results cannot carry evidence")
        if any(
            item.record_kind not in {"source_document", "search_summary"}
            for item in self.records
        ):
            raise ValueError("provider evidence record kind is invalid")


class ResearchSourceProvider(Protocol):
    """Explicitly injected provider. Implementations may access one source kind."""

    provider_id: str
    source_kinds: tuple[str, ...]

    def collect(
        self,
        request: ResearchCollectionRequest,
    ) -> ProviderCollectionResult: ...


class CompanyResearchCollectionService:
    """Execute a planned run only through explicitly injected, isolated providers."""

    def __init__(
        self,
        career_repository,
        *,
        providers: Iterable[ResearchSourceProvider] = (),
        sources: Iterable[ResearchSourceDefinition] = DEFAULT_RESEARCH_SOURCES,
    ) -> None:
        self.career_repository = career_repository
        self.research_repository = career_repository.company_research_v2()
        self._source_definitions = {
            item.source_kind: item for item in tuple(sources)
        }
        self._providers: dict[str, ResearchSourceProvider] = {}
        self._provider_ids: dict[str, str] = {}
        seen_provider_ids: set[str] = set()
        seen_instances: set[int] = set()
        for provider in providers:
            provider_id = normalize_provider_identifier(
                str(getattr(provider, "provider_id", ""))
            )
            source_kinds = tuple(
                str(item).strip()
                for item in getattr(provider, "source_kinds", ())
                if str(item).strip()
            )
            if (
                not provider_id or len(source_kinds) != 1
            ):
                raise ValueError(
                    "each provider needs one credential-free provider_id and exactly one source_kind"
                )
            source_kind = source_kinds[0]
            if source_kind not in self._source_definitions:
                raise ValueError("provider source_kind is not configured")
            if provider_id in seen_provider_ids or id(provider) in seen_instances:
                raise ValueError("provider IDs and instances must be unique")
            if source_kind in self._providers:
                raise ValueError("one source_kind can bind to only one provider instance")
            seen_provider_ids.add(provider_id)
            seen_instances.add(id(provider))
            self._providers[source_kind] = provider
            self._provider_ids[source_kind] = provider_id

    def provider_registry(self) -> dict[str, object]:
        return {
            "mode": "explicit_injection_only",
            "defaultNetworkAccess": False,
            "providers": [
                {
                    "providerId": self._provider_ids[source_kind],
                    "sourceKind": source_kind,
                }
                for source_kind, provider in sorted(self._providers.items())
            ],
            "isolationPolicy": (
                "one provider instance and provider_id may claim exactly one source_kind"
            ),
        }

    def collect_run(
        self,
        run_id: str,
        *,
        authorized_source_kinds: Iterable[str] = (),
    ) -> dict[str, object]:
        run = self.research_repository.get_research_run(run_id.strip())
        if run is None:
            raise KeyError("research run does not exist")
        if run.status != "planned":
            raise ValueError("only a planned research run can be collected")
        if not self._providers:
            return {
                "runId": run.run_id,
                "state": "no_providers",
                "networkCallsPerformed": False,
                "providerCallCount": 0,
                "externalWritesPerformed": False,
                "savedEvidenceIds": [],
                "entries": [],
            }
        authorized = {
            str(item).strip() for item in authorized_source_kinds if str(item).strip()
        }
        running = self.research_repository.update_research_run_status(
            run.run_id,
            status="running",
            expected_version=run.version,
            expected_fingerprint=run.fingerprint(),
        )
        entry_results: list[dict[str, object]] = []
        saved_evidence_ids: list[str] = []
        blocked = False
        provider_call_count = 0
        for index, entry in enumerate(running.query_plan):
            source_kind = str(entry.get("source_kind", "")).strip()
            research_topic = str(entry.get("research_topic", "")).strip()
            definition = self._source_definitions.get(source_kind)
            provider = self._providers.get(source_kind)
            if definition is None or not research_topic:
                blocked = True
                entry_results.append(
                    {
                        "index": index,
                        "sourceKind": source_kind,
                        "state": "invalid_plan_entry",
                        "savedEvidenceIds": [],
                    }
                )
                continue
            if definition.authorization_required and source_kind not in authorized:
                blocked = True
                entry_results.append(
                    {
                        "index": index,
                        "sourceKind": source_kind,
                        "state": "authorization_required",
                        "savedEvidenceIds": [],
                    }
                )
                continue
            if provider is None:
                blocked = True
                entry_results.append(
                    {
                        "index": index,
                        "sourceKind": source_kind,
                        "state": "provider_not_injected",
                        "savedEvidenceIds": [],
                    }
                )
                continue
            request = ResearchCollectionRequest(
                run_id=running.run_id,
                entity_id=running.entity_id,
                opportunity_id=running.opportunity_id,
                provider_id=self._provider_ids[source_kind],
                source_kind=source_kind,
                source_category=definition.source_category,
                source_tier=definition.source_tier,
                dimension=str(entry["dimension"]),
                research_topic=research_topic,
                query=str(entry["query"]),
            )
            try:
                provider_call_count += 1
                result = provider.collect(request)
                if not isinstance(result, ProviderCollectionResult):
                    raise TypeError("provider must return ProviderCollectionResult")
                result.validate()
            except Exception:
                result = ProviderCollectionResult(
                    status="failed",
                    error_code="provider_exception",
                )
            if result.status != "completed":
                blocked = True
                entry_results.append(
                    {
                        "index": index,
                        "providerId": request.provider_id,
                        "sourceKind": source_kind,
                        "state": result.status,
                        "errorCode": result.error_code or result.status,
                        "savedEvidenceIds": [],
                    }
                )
                continue
            entry_evidence_ids: list[str] = []
            try:
                prepared_evidence: list[CompanyResearchEvidenceV2] = []
                for record_index, record in enumerate(result.records):
                    safe_url = sanitize_public_reference_url(record.source_url)
                    evidence_id = "provider_evidence:" + semantic_fingerprint(
                        {
                            "runId": running.run_id,
                            "providerId": request.provider_id,
                            "sourceKind": source_kind,
                            "sourceUrl": safe_url,
                            "contentHash": record.content_hash,
                            "entryIndex": index,
                            "recordIndex": record_index,
                        }
                    )
                    evidence = CompanyResearchEvidenceV2(
                        evidence_id=evidence_id,
                        entity_id=running.entity_id,
                        opportunity_id=running.opportunity_id,
                        summary=record.summary,
                        source_url=safe_url,
                        source_title=record.source_title,
                        source_family=normalized_source_family(safe_url),
                        dimension=request.dimension,
                        research_topic=request.research_topic,
                        source_category=request.source_category,
                        source_kind=request.source_kind,
                        provider_id=request.provider_id,
                        supplementary_only=definition.supplementary_only,
                        source_tier=request.source_tier,
                        published_at=record.published_at,
                        captured_at=record.captured_at,
                        confidence=record.confidence,
                        claim_type="reported_claim",
                        stance=record.stance,
                        relation=record.relation,
                        verification_status="pending",
                        criticality=record.criticality,
                        anonymous=(
                            record.anonymous
                            or request.source_category
                            == SourceCategory.EMPLOYEE_REVIEW_INTERVIEW.value
                        ),
                        content_hash=record.content_hash,
                        excerpt=record.excerpt,
                        conclusion_id=record.conclusion_id,
                        contradiction_group_id=record.contradiction_group_id,
                        origin_kind=(
                            "search_summary"
                            if record.record_kind == "search_summary"
                            else f"provider_document:{request.provider_id}"[:64]
                        ),
                        migration_note=(
                            f"collected_by_provider:{request.provider_id}"[:1_000]
                        ),
                    )
                    evidence.validate()
                    prepared_evidence.append(evidence)
                for evidence in prepared_evidence:
                    stored = self.research_repository.save_evidence(evidence)
                    entry_evidence_ids.append(stored.evidence_id)
                    saved_evidence_ids.append(stored.evidence_id)
            except (KeyError, TypeError, ValueError):
                blocked = True
                entry_results.append(
                    {
                        "index": index,
                        "providerId": request.provider_id,
                        "sourceKind": source_kind,
                        "state": "failed",
                        "errorCode": "invalid_provider_evidence",
                        "savedEvidenceIds": entry_evidence_ids,
                    }
                )
                continue
            entry_results.append(
                {
                    "index": index,
                    "providerId": request.provider_id,
                    "sourceKind": source_kind,
                    "state": "completed",
                    "savedEvidenceIds": entry_evidence_ids,
                }
            )
        final_status = "failed" if blocked else "completed"
        finished = self.research_repository.update_research_run_status(
            running.run_id,
            status=final_status,
            expected_version=running.version,
            expected_fingerprint=running.fingerprint(),
            error_code="provider_blocked" if blocked else "",
            error_message=(
                "one or more provider entries were unavailable or blocked"
                if blocked
                else ""
            ),
        )
        return {
            "runId": finished.run_id,
            "runVersion": finished.version,
            "state": finished.status,
            "networkCallsPerformed": provider_call_count > 0,
            "providerCallCount": provider_call_count,
            "externalWritesPerformed": False,
            "savedEvidenceIds": saved_evidence_ids,
            "entries": entry_results,
            "evidencePolicy": {
                "initialClaimType": "reported_claim",
                "initialVerificationStatus": "pending",
                "verificationRequiresSeparateRepositoryGate": True,
            },
        }
