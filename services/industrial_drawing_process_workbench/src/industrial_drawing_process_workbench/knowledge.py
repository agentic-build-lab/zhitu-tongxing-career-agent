from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from .models import DrawingDocument, ProcessCitation, fingerprint


@dataclass(frozen=True, slots=True)
class ProcessCard:
    process_id: str
    title: str
    version: str
    materials: tuple[str, ...]
    required_features: tuple[str, ...]
    operations: tuple[str, ...]
    source_label: str


class ProcessKnowledgeBase:
    def __init__(self, cards: tuple[ProcessCard, ...], *, available: bool = True) -> None:
        self.cards = cards
        self.available = available

    @classmethod
    def from_json(cls, path: str | Path) -> "ProcessKnowledgeBase":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        cards = tuple(
            ProcessCard(
                process_id=item["process_id"],
                title=item["title"],
                version=item["version"],
                materials=tuple(item["materials"]),
                required_features=tuple(item["required_features"]),
                operations=tuple(item["operations"]),
                source_label=item["source_label"],
            )
            for item in raw["cards"]
        )
        return cls(cards)

    def retrieve(self, drawing: DrawingDocument) -> tuple[ProcessCard, ...]:
        if not self.available:
            return ()
        features = {feature.name for feature in drawing.features}
        return tuple(
            card
            for card in self.cards
            if drawing.material in card.materials
            and set(card.required_features).issubset(features)
            and card.source_label == "synthetic_process_card"
        )

    @staticmethod
    def citation(card: ProcessCard) -> ProcessCitation:
        return ProcessCitation(card.process_id, card.title, card.version, card.source_label)

    @staticmethod
    def cards_fingerprint(cards: tuple[ProcessCard, ...]) -> str:
        return fingerprint(
            [
                {
                    "process_id": card.process_id,
                    "version": card.version,
                    "operations": card.operations,
                }
                for card in cards
            ]
        )

