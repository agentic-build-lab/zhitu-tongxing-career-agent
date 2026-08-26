from __future__ import annotations

import pytest

from desktop_reply_agent.candidate_evidence_tab import (
    format_claim_rows,
    merge_claim_details,
    parse_claim_rows,
    split_editor_values,
)


def test_parse_claim_rows_supports_chinese_labels_and_explicit_use_scopes() -> None:
    claims = parse_claim_rows(
        "职责｜内部分析、简历、HR沟通｜负责控制算法设计\n"
        "量化结果｜面试｜将测试覆盖率提升至90%"
    )

    assert claims == [
        {
            "claim_type": "responsibility",
            "statement": "负责控制算法设计",
            "use_scopes": ["analysis", "resume", "recruiter_chat"],
        },
        {
            "claim_type": "quantified_result",
            "statement": "将测试覆盖率提升至90%",
            "use_scopes": ["analysis", "interview"],
        },
    ]


def test_parse_claim_rows_keeps_unstructured_lines_internal_only() -> None:
    claims = parse_claim_rows("熟悉Python\n技能｜掌握MATLAB")

    assert claims == [
        {
            "claim_type": "other",
            "statement": "熟悉Python",
            "use_scopes": ["analysis"],
        },
        {
            "claim_type": "skill",
            "statement": "掌握MATLAB",
            "use_scopes": ["analysis"],
        },
    ]


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("未知类型｜内部分析｜事实", "声明类型无效"),
        ("技能｜公开发布｜事实", "使用范围无效"),
        ("技能｜内部分析｜", "缺少事实声明"),
    ],
)
def test_parse_claim_rows_rejects_unknown_or_incomplete_rows(
    row: str,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        parse_claim_rows(row)


def test_claim_row_format_round_trip_preserves_purpose_isolation() -> None:
    original = [
        {
            "claim_type": "achievement",
            "statement": "完成机器人控制系统联调",
            "use_scopes": ["analysis", "resume", "interview"],
        },
        {
            "claimType": "experience",
            "statement": "参与需求澄清",
            "useScopes": ["analysis", "recruiter_chat"],
        },
    ]

    rendered = format_claim_rows(original)

    assert "成果｜内部分析、简历、面试｜完成机器人控制系统联调" in rendered
    assert parse_claim_rows(rendered) == [
        {
            "claim_type": "achievement",
            "statement": "完成机器人控制系统联调",
            "use_scopes": ["analysis", "resume", "interview"],
        },
        {
            "claim_type": "experience",
            "statement": "参与需求澄清",
            "use_scopes": ["analysis", "recruiter_chat"],
        },
    ]


def test_merge_claim_details_preserves_identifiers_and_hidden_metadata() -> None:
    existing = [
        {
            "claim_id": "claim_1",
            "claim_type": "skill",
            "statement": "掌握Python",
            "use_scopes": ["analysis"],
            "skills": ["Python"],
            "metrics": ["项目代码可复现"],
            "source_reference": "local:project/readme.md",
        },
        {
            "claim_id": "claim_2",
            "claim_type": "experience",
            "statement": "旧表述",
            "use_scopes": ["analysis"],
            "tags": ["项目"],
        },
    ]
    parsed = [
        {
            "claim_type": "skill",
            "statement": "掌握Python",
            "use_scopes": ["analysis", "resume"],
        },
        {
            "claim_type": "experience",
            "statement": "改进后的表述",
            "use_scopes": ["analysis", "interview"],
        },
    ]

    merged = merge_claim_details(parsed, existing)

    assert merged[0]["claim_id"] == "claim_1"
    assert merged[0]["skills"] == ["Python"]
    assert merged[0]["source_reference"] == "local:project/readme.md"
    assert merged[0]["use_scopes"] == ["analysis", "resume"]
    assert merged[1]["claim_id"] == "claim_2"
    assert merged[1]["tags"] == ["项目"]
    assert merged[1]["statement"] == "改进后的表述"


def test_split_editor_values_normalizes_commas_lines_and_duplicates() -> None:
    assert split_editor_values(
        "Python，MATLAB\nPython, ROS\n",
        comma_separated=True,
    ) == ["Python", "MATLAB", "ROS"]
    assert split_editor_values("职责一\n职责一\n职责二") == ["职责一", "职责二"]
