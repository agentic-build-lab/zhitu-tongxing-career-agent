from __future__ import annotations

import sqlite3
from uuid import uuid4

import pytest

from desktop_reply_agent.career_models import JobOpportunity
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.offer_decision import (
    OfferDecisionRepository,
    OfferDecisionService,
)
from desktop_reply_agent.offer_models import (
    OfferClaimType,
    OfferDecisionPreferences,
    OfferInference,
    OfferResolutionStatus,
    OfferReviewStatus,
    OfferScenarioStatus,
    OfferSourceType,
    OfferTermClaim,
    OfferTermResolution,
    OfferVersionStatus,
)


def _workspace(tmp_path, opportunity_id: str = "job_offer"):
    career = CareerRepository(tmp_path / f"{opportunity_id}.sqlite3")
    career.upsert_opportunity(
        JobOpportunity(
            opportunity_id=opportunity_id,
            company_name=f"{opportunity_id}公司",
            job_title="自动化工程师",
        )
    )
    offers = OfferDecisionRepository(career)
    package, version = offers.create_offer(
        opportunity_id,
        source_label="用户核对的书面Offer",
    )
    return career, offers, package, version


def _confirmed_term(
    repository: OfferDecisionRepository,
    offer_version_id: str,
    term_code: str,
    value,
    *,
    claim_type: OfferClaimType = OfferClaimType.DOCUMENT_FACT,
):
    claim = repository.add_claim(
        OfferTermClaim(
            claim_id=f"claim_{uuid4().hex}",
            offer_version_id=offer_version_id,
            term_code=term_code,
            value=value,
            claim_type=claim_type,
            source_type=OfferSourceType.MANUAL,
            source_reference="offer_document_sha256:demo",
            source_excerpt=f"{term_code}={value}",
            confidence=95,
            review_status=OfferReviewStatus.USER_CONFIRMED,
        ),
        actor="user",
    )
    repository.resolve_term(
        OfferTermResolution(
            offer_version_id=offer_version_id,
            term_code=term_code,
            selected_claim_id=claim.claim_id,
            resolution_status=OfferResolutionStatus.CONFIRMED,
        ),
        actor="user",
    )
    return claim


def _full_offer(
    tmp_path,
    opportunity_id: str,
    *,
    monthly_base_minor: int = 2_000_000,
    currency: str = "CNY",
):
    _, repository, package, version = _workspace(tmp_path, opportunity_id)
    values = {
        "currency": currency,
        "base_salary_amount_minor": monthly_base_minor,
        "base_salary_period": "month",
        "guaranteed_salary_months": 12,
        "annual_allowance_minor": 1_200_000,
        "variable_bonus_min_minor": 2_000_000,
        "variable_bonus_max_minor": 4_000_000,
        "signing_bonus_minor": 1_000_000,
        "equity_annual_reference_minor": 6_000_000,
        "weekly_hours_min": 40,
        "weekly_hours_max": 50,
        "office_days_per_week": 5,
    }
    for code, value in values.items():
        _confirmed_term(repository, version.offer_version_id, code, value)
    confirmed = repository.confirm_version(version.offer_version_id)
    scenario = repository.save_scenario(
        confirmed.offer_version_id,
        {
            "expected_weekly_hours_min": 40,
            "expected_weekly_hours_max": 50,
            "one_way_commute_minutes_min": 30,
            "one_way_commute_minutes_max": 40,
            "office_days_per_week": 5,
            "working_weeks_per_year": 48,
            "bonus_realization_bps": 8_000,
            "equity_haircut_bps": 5_000,
            "monthly_commute_cost_minor": 50_000,
        },
    )
    return repository, package, confirmed, scenario


def test_fact_ledger_rejects_user_assumption_and_model_inference_types() -> None:
    with pytest.raises(ValueError):
        OfferClaimType("user_assumption")
    with pytest.raises(ValueError):
        OfferClaimType("model_inference")


def test_source_fact_requires_traceable_reference() -> None:
    claim = OfferTermClaim(
        claim_id="no_source",
        offer_version_id="version",
        term_code="currency",
        value="CNY",
        claim_type=OfferClaimType.DOCUMENT_FACT,
        source_type=OfferSourceType.OFFER_DOCUMENT,
    )
    with pytest.raises(ValueError, match="可追溯来源"):
        claim.validate()


def test_non_user_cannot_confirm_claim_or_resolution(tmp_path) -> None:
    _, repository, _, version = _workspace(tmp_path)
    with pytest.raises(ValueError, match="只有用户"):
        repository.add_claim(
            OfferTermClaim(
                claim_id="system_claim",
                offer_version_id=version.offer_version_id,
                term_code="currency",
                value="CNY",
                claim_type=OfferClaimType.DOCUMENT_FACT,
                source_type=OfferSourceType.MANUAL,
                review_status=OfferReviewStatus.USER_CONFIRMED,
            ),
            actor="system",
        )


def test_unreviewed_extraction_cannot_become_resolved_fact(tmp_path) -> None:
    _, repository, _, version = _workspace(tmp_path)
    claim = repository.add_claim(
        OfferTermClaim(
            claim_id="ocr_candidate",
            offer_version_id=version.offer_version_id,
            term_code="currency",
            value="CNY",
            claim_type=OfferClaimType.DOCUMENT_FACT,
            source_type=OfferSourceType.OFFER_DOCUMENT,
            source_reference="offer_document_sha256:ocr_demo",
            review_status=OfferReviewStatus.UNREVIEWED,
        ),
        actor="system",
    )
    with pytest.raises(ValueError, match="用户已复核"):
        repository.resolve_term(
            OfferTermResolution(
                offer_version_id=version.offer_version_id,
                term_code="currency",
                selected_claim_id=claim.claim_id,
                resolution_status=OfferResolutionStatus.CONFIRMED,
            )
        )


def test_confirmed_version_is_immutable_and_revision_supersedes_it(tmp_path) -> None:
    _, repository, package, first = _workspace(tmp_path)
    _confirmed_term(repository, first.offer_version_id, "currency", "CNY")
    first = repository.confirm_version(first.offer_version_id)

    with pytest.raises(ValueError, match="不可原地修改"):
        _confirmed_term(repository, first.offer_version_id, "base_salary_amount_minor", 1)

    revision = repository.create_revision(package.offer_id, source_label="修订版")
    assert revision.version == 2
    assert revision.supersedes_version_id == first.offer_version_id
    assert repository.resolved_claims(revision.offer_version_id)["currency"].value == "CNY"
    _confirmed_term(repository, revision.offer_version_id, "base_salary_amount_minor", 2_500_000)
    revision = repository.confirm_version(revision.offer_version_id)

    assert revision.status is OfferVersionStatus.USER_CONFIRMED
    assert repository.get_version(first.offer_version_id).status is OfferVersionStatus.SUPERSEDED
    assert repository.get_package(package.offer_id).current_version_id == revision.offer_version_id


def test_same_semantic_terms_have_same_fingerprint_despite_record_ids(tmp_path) -> None:
    fingerprints = []
    for suffix in ("a", "b"):
        _, repository, _, version = _workspace(tmp_path, f"job_{suffix}")
        _confirmed_term(repository, version.offer_version_id, "currency", "CNY")
        _confirmed_term(repository, version.offer_version_id, "base_salary_amount_minor", 2_000_000)
        confirmed = repository.confirm_version(version.offer_version_id)
        fingerprints.append(confirmed.terms_fingerprint)
    assert fingerprints[0] == fingerprints[1]


def test_draft_offer_cannot_enter_decision_calculation(tmp_path) -> None:
    _, repository, _, version = _workspace(tmp_path)
    with pytest.raises(ValueError, match="用户确认"):
        OfferDecisionService(repository).calculate(version.offer_version_id)


def test_unknown_cash_components_remain_partial_instead_of_zero(tmp_path) -> None:
    _, repository, _, version = _workspace(tmp_path)
    for code, value in {
        "currency": "CNY",
        "base_salary_amount_minor": 2_000_000,
        "base_salary_period": "month",
        "guaranteed_salary_months": 12,
    }.items():
        _confirmed_term(repository, version.offer_version_id, code, value)
    confirmed = repository.confirm_version(version.offer_version_id)

    calculation = OfferDecisionService(repository).calculate(confirmed.offer_version_id)
    first_year = calculation.metrics["first_year_expected_cash_range_minor"]

    assert first_year.state == "partial"
    assert first_year.value == {"knownMin": 24_000_000, "knownMax": 24_000_000}
    assert first_year.value != {"min": 24_000_000, "max": 24_000_000}
    assert "signing_bonus_minor" in first_year.missing_inputs
    assert "variable_bonus_min_minor" in calculation.missing_terms


def test_bonus_and_equity_require_explicit_user_assumptions(tmp_path) -> None:
    _, repository, _, version = _workspace(tmp_path)
    for code, value in {
        "currency": "CNY",
        "base_salary_amount_minor": 2_000_000,
        "base_salary_period": "month",
        "guaranteed_salary_months": 12,
        "annual_allowance_minor": 1_000_000,
        "variable_bonus_min_minor": 2_000_000,
        "variable_bonus_max_minor": 4_000_000,
        "signing_bonus_minor": 500_000,
        "equity_annual_reference_minor": 6_000_000,
    }.items():
        _confirmed_term(repository, version.offer_version_id, code, value)
    confirmed = repository.confirm_version(version.offer_version_id)

    calculation = OfferDecisionService(repository).calculate(
        confirmed.offer_version_id
    )

    recurring = calculation.metrics["annual_expected_recurring_cash_range_minor"]
    equity = calculation.metrics["annual_equity_reference_minor"]
    assert recurring.state == "partial"
    assert "bonus_realization_bps" in recurring.missing_inputs
    assert equity.state == "unknown"
    assert "equity_haircut_bps" in equity.missing_inputs
    assert calculation.user_assumptions == {}
    assert {"bonus_realization_bps", "equity_haircut_bps"} <= set(
        calculation.missing_terms
    )


def test_confirmed_offer_refuses_calculation_after_database_tampering(tmp_path) -> None:
    repository, _, version, scenario = _full_offer(tmp_path, "job_tampered")
    with sqlite3.connect(repository.path) as connection:
        connection.execute(
            """
            UPDATE offer_term_claims SET value_json = '999999999'
            WHERE offer_version_id = ? AND term_code = 'base_salary_amount_minor'
            """,
            (version.offer_version_id,),
        )

    with pytest.raises(ValueError, match="条款数据已发生变化|内容哈希不一致"):
        OfferDecisionService(repository).calculate(
            version.offer_version_id,
            scenario_id=scenario.scenario_id,
        )


def test_calculation_uses_one_read_snapshot_when_terms_change_mid_read(tmp_path) -> None:
    repository, _, version, scenario = _full_offer(tmp_path, "job_snapshot_race")

    class InterleavingRepository(OfferDecisionRepository):
        def __init__(self, database) -> None:
            super().__init__(database)
            self.mutated = False

        def _terms_fingerprint_from_connection(
            self,
            connection: sqlite3.Connection,
            offer_version_id: str,
        ) -> str:
            fingerprint = super()._terms_fingerprint_from_connection(
                connection,
                offer_version_id,
            )
            if not self.mutated:
                with sqlite3.connect(self.path, timeout=5.0) as writer:
                    writer.execute("PRAGMA busy_timeout = 5000")
                    writer.execute(
                        """
                        UPDATE offer_term_claims SET value_json = '999999999'
                        WHERE offer_version_id = ?
                          AND term_code = 'base_salary_amount_minor'
                        """,
                        (offer_version_id,),
                    )
                self.mutated = True
            return fingerprint

    interleaving = InterleavingRepository(repository.path)
    calculation = OfferDecisionService(interleaving).calculate(
        version.offer_version_id,
        scenario_id=scenario.scenario_id,
    )

    assert interleaving.mutated is True
    assert calculation.confirmed_facts["base_salary_amount_minor"] == 2_000_000

    # The concurrent write becomes visible only to the next calculation, which
    # must retain the ordinary post-confirmation tamper guard.
    with pytest.raises(ValueError):
        OfferDecisionService(repository).calculate(
            version.offer_version_id,
            scenario_id=scenario.scenario_id,
        )


def test_deterministic_cash_time_commute_and_effective_hourly_calculation(tmp_path) -> None:
    repository, _, version, scenario = _full_offer(tmp_path, "job_complete")
    calculation = OfferDecisionService(repository).calculate(
        version.offer_version_id,
        scenario_id=scenario.scenario_id,
    )

    assert calculation.confirmed_facts["base_salary_amount_minor"] == 2_000_000
    assert calculation.fact_provenance["base_salary_amount_minor"] == {
        "claimId": calculation.fact_provenance["base_salary_amount_minor"]["claimId"],
        "claimType": "document_fact",
        "sourceType": "manual",
        "sourceReference": "offer_document_sha256:demo",
        "confidence": 95,
        "knowledgeKind": "source_claim",
    }
    assert calculation.user_assumptions["bonus_realization_bps"] == 8_000
    assert calculation.metrics["annual_base_cash_minor"].value == {
        "min": 24_000_000,
        "max": 24_000_000,
    }
    assert calculation.metrics["annual_expected_recurring_cash_range_minor"].value == {
        "min": 26_800_000,
        "max": 28_400_000,
    }
    assert calculation.metrics["first_year_expected_cash_range_minor"].value == {
        "min": 27_800_000,
        "max": 29_400_000,
    }
    assert calculation.metrics["annual_equity_reference_minor"].value == {
        "min": 3_000_000,
        "max": 3_000_000,
    }
    assert calculation.metrics["annual_work_hours_range"].value == {
        "min": 1920.0,
        "max": 2400.0,
    }
    assert calculation.metrics["annual_commute_hours_range"].value == {
        "min": 240.0,
        "max": 320.0,
    }
    assert calculation.metrics["annual_time_burden_hours_range"].value == {
        "min": 2160.0,
        "max": 2720.0,
    }
    assert calculation.metrics["effective_hourly_recurring_cash_range_minor"].value == {
        "min": 9853,
        "max": 13148,
    }


def test_user_assumptions_are_versioned_and_change_input_fingerprint(tmp_path) -> None:
    repository, _, version, first = _full_offer(tmp_path, "job_scenario")
    service = OfferDecisionService(repository)
    first_calculation = service.calculate(version.offer_version_id)
    second = repository.save_scenario(
        version.offer_version_id,
        {
            **first.assumptions,
            "one_way_commute_minutes_max": 90,
        },
    )
    second_calculation = service.calculate(version.offer_version_id)

    assert repository.get_scenario(first.scenario_id).status is OfferScenarioStatus.SUPERSEDED
    assert second.version == first.version + 1
    assert first_calculation.input_fingerprint != second_calculation.input_fingerprint
    assert second_calculation.user_assumptions["one_way_commute_minutes_max"] == 90
    assert "one_way_commute_minutes_max" not in second_calculation.confirmed_facts


def test_partial_comparison_does_not_turn_unknown_growth_and_risk_into_zero(tmp_path) -> None:
    career = CareerRepository(tmp_path / "shared_compare.sqlite3")
    offers = OfferDecisionRepository(career)
    versions = []
    for index, base in enumerate((2_000_000, 1_500_000), start=1):
        job_id = f"shared_job_{index}"
        career.upsert_opportunity(JobOpportunity(job_id, company_name=f"公司{index}", job_title="工程师"))
        _, draft = offers.create_offer(job_id)
        for code, value in {
            "currency": "CNY",
            "base_salary_amount_minor": base,
            "base_salary_period": "month",
            "guaranteed_salary_months": 12,
            "annual_allowance_minor": 0,
            "variable_bonus_min_minor": 0,
            "variable_bonus_max_minor": 0,
            "signing_bonus_minor": 0,
            "equity_annual_reference_minor": 0,
        }.items():
            _confirmed_term(offers, draft.offer_version_id, code, value)
        confirmed = offers.confirm_version(draft.offer_version_id)
        offers.save_scenario(
            confirmed.offer_version_id,
            {
                "expected_weekly_hours_min": 40,
                "expected_weekly_hours_max": 40,
                "one_way_commute_minutes_min": 30,
                "one_way_commute_minutes_max": 30,
                "office_days_per_week": 5,
                "working_weeks_per_year": 48,
            },
        )
        versions.append(confirmed.offer_version_id)
    preferences = OfferDecisionPreferences(preference_id="pref_partial").with_fingerprint()
    comparison = OfferDecisionService(offers).compare(versions, preferences)

    assert comparison["rankingState"] == "partial"
    assert comparison["ranking"] == []
    assert comparison["unknownValuesTreatedAsZero"] is False
    assert all(item["overallScore"] is None for item in comparison["items"])
    assert all(item["unknownWeight"] == 40 for item in comparison["items"])


def test_weekly_hours_constraint_falls_back_to_confirmed_offer_fact(tmp_path) -> None:
    repository, _, version, _ = _full_offer(tmp_path, "job_hours_constraint")
    repository.save_scenario(
        version.offer_version_id,
        {
            "one_way_commute_minutes_min": 20,
            "one_way_commute_minutes_max": 30,
            "office_days_per_week": 5,
            "working_weeks_per_year": 48,
            "bonus_realization_bps": 8_000,
            "equity_haircut_bps": 5_000,
        },
    )
    preferences = OfferDecisionPreferences(
        preference_id="pref_hours",
        maximum_weekly_hours=45,
    ).with_fingerprint()

    comparison = OfferDecisionService(repository).compare(
        [version.offer_version_id],
        preferences,
    )

    assert comparison["items"][0]["hardConstraints"]["maximumWeeklyHours"] == "fail"


def test_complete_comparison_requires_current_bound_model_inferences(tmp_path) -> None:
    career = CareerRepository(tmp_path / "complete_compare.sqlite3")
    offers = OfferDecisionRepository(career)
    versions = []
    calculations = {}
    for index, base in enumerate((2_000_000, 1_500_000), start=1):
        job_id = f"complete_job_{index}"
        career.upsert_opportunity(JobOpportunity(job_id, company_name=f"公司{index}", job_title="工程师"))
        _, draft = offers.create_offer(job_id)
        for code, value in {
            "currency": "CNY",
            "base_salary_amount_minor": base,
            "base_salary_period": "month",
            "guaranteed_salary_months": 12,
            "annual_allowance_minor": 0,
            "variable_bonus_min_minor": 0,
            "variable_bonus_max_minor": 0,
            "signing_bonus_minor": 0,
            "equity_annual_reference_minor": 0,
        }.items():
            _confirmed_term(offers, draft.offer_version_id, code, value)
        version = offers.confirm_version(draft.offer_version_id)
        offers.save_scenario(
            version.offer_version_id,
            {
                "expected_weekly_hours_min": 40,
                "expected_weekly_hours_max": 40,
                "one_way_commute_minutes_min": 30,
                "one_way_commute_minutes_max": 30,
                "office_days_per_week": 5,
                "working_weeks_per_year": 48,
            },
        )
        versions.append(version.offer_version_id)
        calculations[version.offer_version_id] = OfferDecisionService(offers).calculate(
            version.offer_version_id
        )
    inferences = []
    scores = ((80, 70), (60, 90))
    for version_id, (growth, risk) in zip(versions, scores):
        for dimension, score in (("growth", growth), ("risk", risk)):
            inferences.append(
                OfferInference(
                    offer_version_id=version_id,
                    dimension=dimension,
                    score=score,
                    statement=f"{dimension}模型判断",
                    input_fingerprint=calculations[version_id].input_fingerprint,
                    evidence_refs=(f"offer:{version_id}",),
                )
            )
    preferences = OfferDecisionPreferences(preference_id="pref_complete").with_fingerprint()
    comparison = OfferDecisionService(offers).compare(
        versions,
        preferences,
        inferences=inferences,
    )

    assert comparison["rankingState"] == "complete"
    assert comparison["ranking"][0] == versions[0]
    assert all(item["unknownWeight"] == 0 for item in comparison["items"])
    assert comparison["knowledgeSeparation"]["growthAndRisk"] == "model_inference"


def test_stale_model_inference_is_ignored_not_relabelled_as_current(tmp_path) -> None:
    repository, _, version, _ = _full_offer(tmp_path, "job_stale_inference")
    preferences = OfferDecisionPreferences(preference_id="pref_stale").with_fingerprint()
    stale = OfferInference(
        offer_version_id=version.offer_version_id,
        dimension="growth",
        score=99,
        statement="旧版本判断",
        input_fingerprint="0" * 64,
        evidence_refs=("old:evidence",),
    )
    comparison = OfferDecisionService(repository).compare(
        [version.offer_version_id],
        preferences,
        inferences=[stale],
    )

    assert comparison["staleInferences"] == [
        {"offerVersionId": version.offer_version_id, "dimension": "growth"}
    ]
    assert comparison["items"][0]["dimensionScores"]["growth"] is None


def test_different_currencies_are_not_silently_compared(tmp_path) -> None:
    career = CareerRepository(tmp_path / "currency_compare.sqlite3")
    offers = OfferDecisionRepository(career)
    versions = []
    for index, currency in enumerate(("CNY", "USD"), start=1):
        job_id = f"currency_job_{index}"
        career.upsert_opportunity(JobOpportunity(job_id, company_name=f"公司{index}", job_title="工程师"))
        _, draft = offers.create_offer(job_id)
        for code, value in {
            "currency": currency,
            "base_salary_amount_minor": 2_000_000,
            "base_salary_period": "year",
            "annual_allowance_minor": 0,
            "variable_bonus_min_minor": 0,
            "variable_bonus_max_minor": 0,
            "signing_bonus_minor": 0,
        }.items():
            _confirmed_term(offers, draft.offer_version_id, code, value)
        versions.append(offers.confirm_version(draft.offer_version_id).offer_version_id)
    comparison = OfferDecisionService(offers).compare(
        versions,
        OfferDecisionPreferences(preference_id="currency_pref").with_fingerprint(),
    )

    assert comparison["sameCurrency"] is False
    assert all(item["dimensionScores"]["compensation"] is None for item in comparison["items"])
    assert comparison["unknownValuesTreatedAsZero"] is False


def test_preference_weights_must_sum_to_one_hundred() -> None:
    preferences = OfferDecisionPreferences(
        preference_id="bad_pref",
        compensation_weight=50,
    )
    with pytest.raises(ValueError, match="总和等于100"):
        preferences.validate()


def test_preferences_are_versioned_and_round_trip(tmp_path) -> None:
    career = CareerRepository(tmp_path / "preferences.sqlite3")
    repository = OfferDecisionRepository(career)
    first = repository.save_preferences(
        OfferDecisionPreferences(preference_id="pref_v1")
    )
    second = repository.save_preferences(
        OfferDecisionPreferences(
            preference_id="pref_v2",
            compensation_weight=40,
            workload_weight=20,
            commute_weight=10,
            growth_weight=20,
            risk_weight=10,
            maximum_weekly_hours=50,
        )
    )

    assert first.version == 1
    assert repository.get_preferences(first.preference_id).status is OfferScenarioStatus.SUPERSEDED
    loaded = repository.active_preferences()
    assert loaded.preference_id == second.preference_id
    assert loaded.version == 2
    assert loaded.maximum_weekly_hours == 50
    assert loaded.fingerprint == second.fingerprint
