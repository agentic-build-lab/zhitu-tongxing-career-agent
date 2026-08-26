from __future__ import annotations

import pytest

from desktop_reply_agent.career_preference_signals import (
    matched_industry_preferences,
)


@pytest.mark.parametrize(
    ("opportunity_text", "expected"),
    [
        ("负责餐饮门店智能化运营平台建设", ("餐饮与连锁零售",)),
        ("服务连锁零售企业的数字化升级", ("餐饮与连锁零售",)),
        ("建设供应链智能化协同系统", ("物流与供应链",)),
    ],
)
def test_compound_industry_preferences_match_meaningful_parts(
    opportunity_text: str,
    expected: tuple[str, ...],
) -> None:
    configured = ["餐饮与连锁零售", "物流与供应链"]

    assert matched_industry_preferences(configured, opportunity_text) == expected


@pytest.mark.parametrize(
    "opportunity_text",
    [
        "在线教育课程平台研发",
        "金融风控模型与保险精算",
        "游戏客户端图形渲染",
    ],
)
def test_compound_industry_preferences_do_not_match_unrelated_text(
    opportunity_text: str,
) -> None:
    configured = ["餐饮与连锁零售", "物流与供应链"]

    assert matched_industry_preferences(configured, opportunity_text) == ()
