from desktop_reply_agent.message_parser import MessageParser, parse_chat_messages
from desktop_reply_agent.models import MessageDirection, OcrToken


def token(
    text: str,
    left: int,
    top: int,
    right: int,
    bottom: int,
    confidence: float = 0.99,
) -> OcrToken:
    return OcrToken(text, confidence, left, top, right, bottom)


def test_parser_reconstructs_multiline_bubbles_and_directions() -> None:
    parser = MessageParser(
        chat_width=1000,
        alignment_dead_zone_ratio=0.08,
        minimum_confidence=0.5,
    )
    messages = parser.parse(
        [
            token("你好", 100, 10, 140, 30),
            token("，想问一下", 145, 10, 270, 30),
            token("这个岗位还在招吗", 100, 34, 300, 54),
            token("昨天 18:30", 430, 90, 570, 110),
            token("还在的", 760, 140, 900, 160),
            token("应被过滤", 100, 200, 250, 220, confidence=0.1),
        ],
        observed_at="2026-07-11T01:02:03+00:00",
    )

    assert [message.direction for message in messages] == [
        MessageDirection.OTHER,
        MessageDirection.SYSTEM,
        MessageDirection.SELF,
    ]
    assert messages[0].text == "你好，想问一下\n这个岗位还在招吗"
    assert messages[0].left == 100
    assert messages[0].bottom == 54
    assert all(
        message.observed_at == "2026-07-11T01:02:03+00:00"
        for message in messages
    )


def test_parser_keeps_same_side_lines_separate_when_vertical_gap_is_large() -> None:
    messages = parse_chat_messages(
        [
            token("第一条", 80, 10, 220, 30),
            token("第二条", 80, 80, 220, 100),
        ],
        chat_width=800,
        line_merge_gap_ratio=0.5,
    )

    assert len(messages) == 2
    assert all(message.direction is MessageDirection.OTHER for message in messages)


def test_parser_validates_configuration() -> None:
    try:
        MessageParser(chat_width=0)
    except ValueError as error:
        assert "chat_width" in str(error)
    else:
        raise AssertionError("invalid chat width should fail")


def test_group_parser_binds_known_sender_names_to_following_bubbles() -> None:
    parser = MessageParser(chat_width=800, line_merge_gap_ratio=0.5)

    messages = parser.parse(
        [
            token("磊", 100, 10, 125, 22),
            token("钱没到账，明天再确认", 100, 28, 310, 50),
            token("妈妈", 100, 75, 145, 87),
            token("地址发我一下", 100, 93, 240, 115),
            token("好的", 650, 150, 720, 172),
        ],
        group_member_names=("磊", "妈妈"),
    )

    assert [(item.sender_name, item.text) for item in messages] == [
        ("磊", "钱没到账，明天再确认"),
        ("妈妈", "地址发我一下"),
        ("", "好的"),
    ]
    assert [item.direction for item in messages] == [
        MessageDirection.OTHER,
        MessageDirection.OTHER,
        MessageDirection.SELF,
    ]
