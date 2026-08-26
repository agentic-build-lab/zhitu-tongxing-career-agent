from __future__ import annotations

from desktop_reply_agent.job_decision_dossier_tab import (
    decision_dossier_header_values,
)


def test_header_separates_value_confidence_and_execution_state() -> None:
    values = decision_dossier_header_values(
        {
            "decision": {
                "valueState": {"label": "高优先级候选岗位（初筛）"},
                "confidenceState": {"label": "仅有规则初筛"},
                "executionState": {"stage": "analysis_required"},
            },
        }
    )

    assert values == (
        "投递价值：高优先级候选岗位（初筛）",
        "结论可信度：仅有规则初筛",
        "执行状态：analysis_required",
    )
