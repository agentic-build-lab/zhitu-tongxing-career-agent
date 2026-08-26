from __future__ import annotations

from collections.abc import Mapping


PROFILE_DECLARATION_EVIDENCE_MATURITY = 35
CONFIRMED_CLAIM_EVIDENCE_MATURITY = 70
DEMONSTRATED_PROJECT_EVIDENCE_MATURITY = 85
VERIFIABLE_RESULT_EVIDENCE_MATURITY = 100


def confirmed_claim_evidence_maturity(
    claim: Mapping[str, object],
) -> int:
    """Return the shared maturity score for a user-confirmed atomic claim."""

    source_reference = str(claim.get("sourceRef", "")).strip()
    raw_metrics = claim.get("metrics", [])
    has_metrics = isinstance(raw_metrics, (list, tuple)) and any(
        str(value).strip() for value in raw_metrics
    )
    evidence_type = str(claim.get("evidenceType", "")).strip()
    if has_metrics and source_reference:
        return VERIFIABLE_RESULT_EVIDENCE_MATURITY
    if (
        evidence_type in {"project", "work", "publication"}
        and source_reference
    ):
        return DEMONSTRATED_PROJECT_EVIDENCE_MATURITY
    return CONFIRMED_CLAIM_EVIDENCE_MATURITY
