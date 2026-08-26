from __future__ import annotations

from desktop_reply_agent.career_models import (
    JobOpportunity,
    opportunity_source_fingerprint,
)


def _opportunity(*, observed_at: str, jd_text: str = "Current JD") -> JobOpportunity:
    return JobOpportunity(
        "job_fingerprint",
        company_name="Example Company",
        job_title="AI Engineer",
        source_external_id="stable-job-id",
        source_url="https://www.zhipin.com/job_detail/example.html",
        jd_text=jd_text,
        listing_status="active_public",
        listing_status_reason="visible exact job page",
        listing_status_observed_at=observed_at,
        listing_status_source="boss_visible_exact_job_page",
    )


def test_source_fingerprint_ignores_a_read_only_listing_refresh_timestamp() -> None:
    first = _opportunity(observed_at="2026-08-15T10:00:00+00:00")
    refreshed = _opportunity(observed_at="2026-08-15T11:00:00+00:00")

    assert opportunity_source_fingerprint(first) == opportunity_source_fingerprint(
        refreshed
    )


def test_source_fingerprint_ignores_listing_status_provenance_refresh() -> None:
    first = _opportunity(observed_at="2026-08-15T10:00:00+00:00")
    refreshed = _opportunity(observed_at="2026-08-15T11:00:00+00:00")
    refreshed.listing_status_reason = "explicit status imported earlier"
    refreshed.listing_status_source = "explicit_status"

    assert opportunity_source_fingerprint(first) == opportunity_source_fingerprint(
        refreshed
    )


def test_source_fingerprint_ignores_boss_security_check_query_rotation() -> None:
    first = _opportunity(observed_at="2026-08-15T10:00:00+00:00")
    refreshed = _opportunity(observed_at="2026-08-15T11:00:00+00:00")
    first.source_url += "?_security_check=1_100"
    refreshed.source_url += "?_security_check=1_200"

    assert opportunity_source_fingerprint(first) == opportunity_source_fingerprint(
        refreshed
    )


def test_source_fingerprint_changes_with_the_stable_external_job_id() -> None:
    first = _opportunity(observed_at="2026-08-15T10:00:00+00:00")
    changed = _opportunity(observed_at="2026-08-15T10:00:00+00:00")
    changed.source_external_id = "different-job-id"

    assert opportunity_source_fingerprint(first) != opportunity_source_fingerprint(
        changed
    )


def test_source_fingerprint_still_changes_when_the_jd_changes() -> None:
    first = _opportunity(observed_at="2026-08-15T10:00:00+00:00")
    changed = _opportunity(
        observed_at="2026-08-15T11:00:00+00:00",
        jd_text="Changed JD",
    )

    assert opportunity_source_fingerprint(first) != opportunity_source_fingerprint(changed)
