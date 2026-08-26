from PIL import Image, ImageDraw

from desktop_reply_agent.conversation_list_monitor import ConversationListMonitor
from desktop_reply_agent.engagement_profiles import ContactProfile
from desktop_reply_agent.models import OcrToken


def list_image(*, unread_y: int | None = None) -> Image.Image:
    image = Image.new("RGB", (240, 500), "white")
    if unread_y is not None:
        ImageDraw.Draw(image).ellipse((46, unread_y - 25, 58, unread_y - 13), fill=(244, 55, 61))
    return image


def test_exact_direct_name_with_unread_badge_is_selected() -> None:
    entries = ConversationListMonitor().locate(
        list_image(unread_y=100),
        [OcrToken("妈妈", 0.99, 90, 90, 140, 110)],
        [ContactProfile("mother", "妈妈")],
    )
    assert len(entries) == 1
    assert entries[0].display_name == "妈妈"
    assert entries[0].unread is True


def test_single_character_name_does_not_match_group_title() -> None:
    entries = ConversationListMonitor().locate(
        list_image(unread_y=100),
        [OcrToken("妈妈、磊", 0.99, 90, 90, 170, 110)],
        [
            ContactProfile("mother", "妈妈"),
            ContactProfile("lei", "磊"),
        ],
    )
    assert entries == []


def test_split_group_title_with_two_names_on_same_row_is_rejected() -> None:
    entries = ConversationListMonitor().locate(
        list_image(unread_y=100),
        [
            OcrToken("妈妈", 0.99, 90, 90, 135, 110),
            OcrToken("磊", 0.99, 140, 90, 160, 110),
        ],
        [
            ContactProfile("mother", "妈妈"),
            ContactProfile("lei", "磊"),
        ],
    )
    assert entries == []


def test_exact_name_without_red_badge_is_passive_entry() -> None:
    entries = ConversationListMonitor().locate(
        list_image(),
        [OcrToken("磊", 0.99, 90, 190, 115, 210)],
        [ContactProfile("lei", "磊")],
    )
    assert len(entries) == 1
    assert entries[0].unread is False
