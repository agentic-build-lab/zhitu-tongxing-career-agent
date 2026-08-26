from __future__ import annotations

import re
from typing import Any

from .models import ReplyBundle, ReplyCandidate, ReplyRisk, normalize_message_text


AI_FLAVORED_PHRASES = (
    "作为一个AI",
    "作为AI",
    "作为人工智能",
    "很高兴为你解答",
    "希望以上内容对你有所帮助",
    "希望我的回答对你有帮助",
    "如果还有其他问题，请随时告诉我",
    "请问还有什么可以帮您",
)


RISK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("涉及薪资或报价", re.compile(r"薪资|工资|月薪|年薪|税前|税后|期望薪酬|薪酬|offer", re.I)),
    ("涉及合同或法律承诺", re.compile(r"合同|协议|违约|保密|竞业|签约|法律责任")),
    ("涉及付款或账户", re.compile(r"付款|转账|收款|银行卡|支付宝|微信支付|保证金|押金|费用")),
    ("涉及身份或敏感信息", re.compile(r"身份证|护照|银行卡号|验证码|家庭住址|身份证明")),
    ("包含网址或外部链接", re.compile(r"https?://|www\.", re.I)),
    (
        "包含强承诺",
        re.compile(r"(?:我|本人).{0,6}(?:保证|承诺|确定入职|一定到岗|接受报价|同意签署)"),
    ),
)


def sanitize_reply(text: str) -> str:
    normalized = normalize_message_text(text)
    normalized = re.sub(r"^```(?:json|text)?\s*|\s*```$", "", normalized, flags=re.I)
    normalized = normalized.strip(" \t\r\n\"'“”‘’")
    for phrase in AI_FLAVORED_PHRASES:
        normalized = normalized.replace(phrase, "")
    normalized = re.sub(r"^[：:，,。.!！?？;；\s]+", "", normalized)
    normalized = re.sub(r"\s+([，。！？、；：])", r"\1", normalized)
    return normalized.strip()


def classify_reply_risk(text: str) -> tuple[ReplyRisk, tuple[str, ...]]:
    reasons = tuple(
        reason for reason, pattern in RISK_PATTERNS if pattern.search(text)
    )
    return (ReplyRisk.REVIEW, reasons) if reasons else (ReplyRisk.LOW, ())


def reply_bundle_from_payload(
    payload: dict[str, Any],
    maximum_characters: int,
) -> ReplyBundle:
    raw_candidates = payload.get("candidates")
    best_index = payload.get("best_index")
    if not isinstance(raw_candidates, list) or len(raw_candidates) != 3:
        raise ValueError("模型必须返回恰好 3 条候选回复")
    if not isinstance(best_index, int) or best_index not in (0, 1, 2):
        raise ValueError("模型返回了无效的 best_index")

    candidates: list[ReplyCandidate] = []
    seen: set[str] = set()
    for raw_candidate in raw_candidates:
        if not isinstance(raw_candidate, dict):
            raise ValueError("候选回复必须是 JSON object")
        text = sanitize_reply(str(raw_candidate.get("text", "")))
        tone = sanitize_reply(str(raw_candidate.get("tone", "自然"))) or "自然"
        if not text:
            raise ValueError("候选回复不能为空")
        if len(text) > maximum_characters:
            raise ValueError(
                f"候选回复超过 {maximum_characters} 个字符，已阻止自动使用"
            )
        comparison_key = text.casefold()
        if comparison_key in seen:
            raise ValueError("三条候选回复不能重复")
        seen.add(comparison_key)
        candidates.append(ReplyCandidate(text=text, tone=tone))

    risk, reasons = classify_reply_risk(candidates[best_index].text)
    return ReplyBundle(
        candidates=tuple(candidates),
        best_index=best_index,
        risk=risk,
        risk_reasons=reasons,
    )
