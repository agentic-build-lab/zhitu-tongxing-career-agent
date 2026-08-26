from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from PIL import Image

from .engagement_profiles import ContactProfile
from .models import OcrToken, normalize_message_text


@dataclass(frozen=True, slots=True)
class ConversationListEntry:
    contact_id: str
    display_name: str
    center_y: int
    unread: bool


class ConversationListMonitor:
    """Finds exact direct-contact rows in a visible conversation list."""

    def locate(
        self,
        image: Image.Image,
        tokens: Sequence[OcrToken],
        contacts: Sequence[ContactProfile],
    ) -> list[ConversationListEntry]:
        entries: list[ConversationListEntry] = []
        contact_terms = {
            contact.contact_id: {
                normalize_message_text(value).casefold()
                for value in (contact.display_name, *contact.aliases)
                if normalize_message_text(value)
            }
            for contact in contacts
            if contact.chat_kind == "direct" and contact.enabled
        }
        for contact in contacts:
            if contact.chat_kind != "direct" or not contact.enabled:
                continue
            terms = contact_terms[contact.contact_id]
            exact = [
                token
                for token in tokens
                if normalize_message_text(token.text).casefold() in terms
            ]
            if len(exact) != 1:
                continue
            token = exact[0]
            center_y = (token.top + token.bottom) // 2
            row_tokens = [
                item
                for item in tokens
                if abs(((item.top + item.bottom) // 2) - center_y) <= 14
            ]
            row_contact_ids = {
                contact_id
                for contact_id, match_terms in contact_terms.items()
                if any(
                    normalize_message_text(item.text).casefold() in match_terms
                    for item in row_tokens
                )
            }
            if len(row_contact_ids) > 1:
                continue
            entries.append(
                ConversationListEntry(
                    contact_id=contact.contact_id,
                    display_name=contact.display_name,
                    center_y=center_y,
                    unread=self._has_unread_badge(image, center_y),
                )
            )
        return entries

    @staticmethod
    def _has_unread_badge(image: Image.Image, center_y: int) -> bool:
        rgb = image.convert("RGB")
        width, height = rgb.size
        x_start = max(0, round(width * 0.04))
        x_end = min(width, round(width * 0.38))
        y_start = max(0, center_y - 34)
        y_end = min(height, center_y + 4)
        red_pixels = 0
        for y in range(y_start, y_end):
            for x in range(x_start, x_end):
                red, green, blue = rgb.getpixel((x, y))
                if red >= 185 and red >= green * 1.45 and red >= blue * 1.35:
                    red_pixels += 1
        return red_pixels >= 12
