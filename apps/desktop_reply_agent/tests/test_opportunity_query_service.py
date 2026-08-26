from __future__ import annotations

from desktop_reply_agent.candidate_location_models import (
    AdministrativeDivisionRef,
    CommuteAssessment,
    OpportunityLocation,
)
from desktop_reply_agent.candidate_location_repository import (
    CandidateLocationRepository,
)
from desktop_reply_agent.career_models import (
    CandidateProfile,
    CareerScoringSettings,
    JobOpportunity,
    OpportunityAssessment,
)
from desktop_reply_agent.career_read_only_reader import ReadOnlyCareerRepository
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.opportunity_query_service import (
    OpportunityQueryService,
    build_application_strategy,
)


class _CountingCareerRepository(CareerRepository):
    def __init__(self, path) -> None:
        self.connection_count = 0
        super().__init__(path)

    def _connect(self):
        self.connection_count += 1
        return super()._connect()


def _repository(tmp_path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(salary_min_k=20))
    repository.upsert_opportunity(
        JobOpportunity(
            "job_known",
            company_name="Known Cash",
            job_title="Agent Engineer",
            city="北京",
            salary_text="20-30K·14薪",
            source="boss",
            field_provenance={
                "application_channel": {"value": "employee_referral"}
            },
            jd_text=(
                "负责企业 AI Agent 工程交付与质量评估。签约奖2万，"
                "绩效奖金2-4个月，提供股权和五险一金。"
            )
            * 3,
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_unknown",
            company_name="Unknown Cash",
            job_title="Agent Engineer",
            city="上海",
            salary_text="面议",
            source="linkedin",
        )
    )
    location_repository = CandidateLocationRepository(repository)
    location_repository.save_opportunity_location(
        OpportunityLocation(
            opportunity_id="job_known",
            raw_text="北京市朝阳区",
            source_type="jd",
            source_reference="https://jobs.example.com/job_known",
            country=AdministrativeDivisionRef(code="CN", name="中国"),
            province=AdministrativeDivisionRef(code="110000", name="北京市"),
            city=AdministrativeDivisionRef(code="110100", name="北京市"),
            county=AdministrativeDivisionRef(code="110105", name="朝阳区"),
            structured_precision="county",
            actor="user",
        )
    )
    location_repository.save_commute_assessment(
        CommuteAssessment(
            assessment_id="commute_job_known",
            profile_id="primary",
            opportunity_id="job_known",
            state="route",
            transport_mode="public_transit",
            one_way_minutes_min=30,
            one_way_minutes_max=45,
            straight_line_km=12.5,
            provider_name="fixture_provider",
            confidence="high",
        )
    )
    return repository


def test_query_filters_county_channel_commute_and_known_compensation(tmp_path) -> None:
    service = OpportunityQueryService(_repository(tmp_path))

    result = service.query(
        filters={
            "countyCodes": ["110105"],
            "applicationChannels": ["employee_referral"],
            "commuteMinutesMax": 45,
            "compensationComponentCodes": ["signing_bonus"],
            "compensationComponentStates": ["known"],
        }
    )

    assert result["count"] == 1
    item = result["items"][0]
    assert item["opportunityId"] == "job_known"
    assert item["applicationChannel"] == "employee_referral"
    assert item["compensationComponentStates"]["signing_bonus"] == "known"
    assert item["compensationComponentStates"]["equity"] == "unquantified"
    assert result["unknownSemantics"]["unknownIsZero"] is False
    assert result["unknownSemantics"]["unknownIsPass"] is False


def test_unknown_numeric_filter_is_explicit_three_state_not_zero_or_pass(tmp_path) -> None:
    service = OpportunityQueryService(_repository(tmp_path))

    excluded = service.query(filters={"monthlySalaryLowKMin": 1})
    included = service.query(
        filters={"monthlySalaryLowKMin": 1, "unknownPolicy": "include"}
    )
    only_unknown = service.query(
        filters={"monthlySalaryLowKMin": 1, "unknownPolicy": "only"}
    )

    assert [item["opportunityId"] for item in excluded["items"]] == ["job_known"]
    assert {item["opportunityId"] for item in included["items"]} == {
        "job_known",
        "job_unknown",
    }
    assert [item["opportunityId"] for item in only_unknown["items"]] == [
        "job_unknown"
    ]


def test_component_missing_state_can_be_filtered_without_inventing_cash(tmp_path) -> None:
    service = OpportunityQueryService(_repository(tmp_path))

    result = service.query(
        filters={
            "compensationComponentCodes": ["cash_allowance"],
            "compensationComponentStates": ["missing"],
            "unknownPolicy": "include",
        },
        sort=[
            {
                "field": "monthlySalaryLowK",
                "direction": "desc",
                "unknowns": "last",
            }
        ],
    )

    assert result["count"] == 2
    assert result["items"][0]["opportunityId"] == "job_known"
    assert all(
        item["compensationComponentStates"]["cash_allowance"] == "missing"
        for item in result["items"]
    )


def test_query_uses_one_consistent_read_snapshot_per_request(tmp_path) -> None:
    repository = _CountingCareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(target_roles=["AI Engineer"]))
    for index in range(8):
        repository.upsert_opportunity(
            JobOpportunity(
                f"job_snapshot_{index}",
                company_name=f"Snapshot Company {index % 2}",
                job_title="AI Engineer",
                city="北京",
                salary_text="20-30K",
                jd_text="负责 AI Agent 产品研发、质量评估与工程交付。" * 4,
                source="fixture",
            )
        )
    repository.connection_count = 0

    result = OpportunityQueryService(repository).query(
        filters={"unknownPolicy": "include"},
        limit=8,
    )

    assert result["count"] == 8
    assert repository.connection_count == 1
    assert len(repository.list_opportunities()) == 8


def test_query_snapshot_preserves_verified_read_only_repository_contract(
    tmp_path,
) -> None:
    repository = _repository(tmp_path)

    result = OpportunityQueryService(
        ReadOnlyCareerRepository(repository.path)
    ).query(filters={"unknownPolicy": "include"}, limit=10)

    assert result["count"] == 2
    assert result["safety"] == {
        "readOnly": True,
        "externalWritesEnabled": False,
    }


def test_remote_job_is_not_penalized_by_city_preference(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(preferred_cities=["北京"], salary_min_k=0)
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_remote_anywhere",
            company_name="Remote Company",
            job_title="Python开发（线上办公）",
            city="上海",
            salary_text="面议",
            source="boss",
            jd_text="岗位明确支持线上办公，可通过Python完成后端接口与测试。",
        )
    )

    result = OpportunityQueryService(repository).query(
        filters={"workModes": ["remote"], "unknownPolicy": "exclude"}
    )

    assert result["count"] == 1
    item = result["items"][0]
    assert item["workMode"] == "remote"
    assert item["preferenceJudgment"]["cityState"] == "remote_unrestricted"
    assert item["preferenceJudgment"]["state"] != "partial"


def test_hiring_relationship_is_projected_and_filterable(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(excluded_industries=["劳务派遣"]))
    repository.upsert_opportunity(
        JobOpportunity(
            "job_dispatch",
            company_name="某人力资源服务有限公司",
            job_title="数据工程师",
            jd_text="劳务派遣岗位，与第三方签订劳动合同，派遣至甲银行工作。",
        )
    )
    repository.upsert_opportunity(
        JobOpportunity(
            "job_direct",
            company_name="某科技有限公司",
            job_title="数据工程师",
            jd_text="公司直聘，与本公司签订劳动合同，非劳务派遣。",
        )
    )

    result = OpportunityQueryService(repository).query(
        filters={
            "hiringRelationshipTypes": ["labor_dispatch"],
            "unknownPolicy": "exclude",
        }
    )

    assert result["count"] == 1
    item = result["items"][0]
    assert item["opportunityId"] == "job_dispatch"
    assert item["hiringRelationship"]["label"] == "劳务派遣"
    assert item["hiringRelationship"]["requiresManualReview"] is True
    assert item["preferenceJudgment"]["hiringRelationshipState"] == "excluded"


def test_experience_stretch_is_visible_but_never_overrides_hard_gate() -> None:
    settings = CareerScoringSettings()
    eligible_stretch = OpportunityAssessment(
        opportunity_id="job_stretch",
        total_score=70,
        fit_score=55,
        salary_score=70,
        company_score=70,
        competition_score=70,
        long_term_score=70,
        application_lane="stretch",
        application_lane_reasons=["岗位要求5年，候选人3年，差距2年"],
    )
    hard_blocked = OpportunityAssessment(
        opportunity_id="job_blocked",
        total_score=70,
        fit_score=20,
        salary_score=70,
        company_score=70,
        competition_score=70,
        long_term_score=70,
        application_lane="stretch",
        application_lane_reasons=["岗位要求5年，候选人3年，差距2年"],
        exclusion_reasons=["学历硬门槛不满足"],
    )

    stretch = build_application_strategy(eligible_stretch, settings)
    blocked = build_application_strategy(hard_blocked, settings)

    assert stretch["lane"] == "stretch"
    assert stretch["stretch"]["allowed"] is True
    assert blocked["sourceLane"] == "stretch"
    assert blocked["lane"] == "excluded"
    assert blocked["stretch"]["allowed"] is False
    assert blocked["hardConstraintsOverridden"] is False
