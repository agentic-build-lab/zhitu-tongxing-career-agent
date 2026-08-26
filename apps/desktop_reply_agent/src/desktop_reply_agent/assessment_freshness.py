from __future__ import annotations

from typing import Any

from .career_store import CareerRepository


def assessment_freshness(
    repository: CareerRepository,
    opportunity_id: str,
) -> dict[str, Any]:
    """Return the one shared freshness judgment for an opportunity assessment."""

    normalized_id = opportunity_id.strip()
    opportunity = repository.get_opportunity(normalized_id)
    if opportunity is None:
        raise ValueError("岗位不存在")
    assessment = repository.get_assessment(normalized_id)
    current_input_fingerprint = repository.assessment_input_fingerprint(normalized_id)
    if assessment is None:
        return {
            "state": "missing",
            "current": False,
            "method": "semantic_input_fingerprint",
            "savedInputFingerprint": "",
            "currentInputFingerprint": current_input_fingerprint,
            "reasons": ["尚未生成岗位匹配分析"],
        }
    if assessment.input_fingerprint:
        current = assessment.input_fingerprint == current_input_fingerprint
        return {
            "state": "current" if current else "stale",
            "current": current,
            "method": "semantic_input_fingerprint",
            "savedInputFingerprint": assessment.input_fingerprint,
            "currentInputFingerprint": current_input_fingerprint,
            "reasons": [] if current else ["候选人、岗位、要求、研究证据或评分策略已变化"],
        }

    return {
        "state": "legacy_stale",
        "current": False,
        "method": "legacy_timestamp_fallback",
        "savedInputFingerprint": "",
        "currentInputFingerprint": current_input_fingerprint,
        "reasons": ["旧版分析缺少完整输入指纹，必须重新分析后才能视为当前结论"],
    }
