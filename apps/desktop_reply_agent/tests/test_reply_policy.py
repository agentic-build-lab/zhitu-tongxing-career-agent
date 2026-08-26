from __future__ import annotations

import pytest

from desktop_reply_agent.models import ReplyRisk
from desktop_reply_agent.reply_policy import (
    classify_reply_risk,
    reply_bundle_from_payload,
    sanitize_reply,
)


def _payload(*texts: str, best_index: int = 0) -> dict[str, object]:
    return {
        "candidates": [
            {"text": text, "tone": tone}
            for text, tone in zip(texts, ("自然", "简短", "友好"), strict=False)
        ],
        "best_index": best_index,
    }


def test_sanitize_reply_removes_markdown_quotes_and_ai_flavored_phrases() -> None:
    raw = '```text\n"作为一个AI，很高兴为你解答：可以呀。"\n```'

    assert sanitize_reply(raw) == "可以呀。"


def test_classify_reply_risk_marks_sensitive_commitments_for_review() -> None:
    risk, reasons = classify_reply_risk("期望薪资可以按税前 30k 来谈")

    assert risk is ReplyRisk.REVIEW
    assert reasons
    assert classify_reply_risk("好的，我先看一下，晚点回复你") == (
        ReplyRisk.LOW,
        (),
    )


def test_reply_bundle_requires_exactly_three_unique_candidates() -> None:
    with pytest.raises(ValueError):
        reply_bundle_from_payload(_payload("一", "二"), maximum_characters=20)

    with pytest.raises(ValueError):
        reply_bundle_from_payload(_payload("一样", "一样", "不同"), 20)


@pytest.mark.parametrize("best_index", [-1, 3, "0", None])
def test_reply_bundle_rejects_invalid_best_index(best_index: object) -> None:
    with pytest.raises(ValueError):
        reply_bundle_from_payload(
            _payload("一", "二", "三", best_index=best_index),  # type: ignore[arg-type]
            maximum_characters=20,
        )


def test_reply_bundle_rejects_overlong_candidate() -> None:
    with pytest.raises(ValueError):
        reply_bundle_from_payload(_payload("123456", "二", "三"), 5)


def test_reply_bundle_risk_is_based_on_selected_candidate() -> None:
    bundle = reply_bundle_from_payload(
        _payload("普通回复", "薪资我保证没问题", "再确认一下", best_index=1),
        maximum_characters=30,
    )

    assert len(bundle.candidates) == 3
    assert bundle.selected_text == "薪资我保证没问题"
    assert bundle.risk is ReplyRisk.REVIEW
    assert bundle.risk_reasons

