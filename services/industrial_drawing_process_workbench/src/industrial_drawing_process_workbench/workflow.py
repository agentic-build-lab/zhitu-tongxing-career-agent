from __future__ import annotations

from .knowledge import ProcessKnowledgeBase
from .models import DrawingDocument, WorkbenchResult, fingerprint


class ProcessWorkbench:
    def __init__(self, knowledge_base: ProcessKnowledgeBase) -> None:
        self.knowledge_base = knowledge_base

    def run(self, drawing: DrawingDocument) -> WorkbenchResult:
        transitions = ["ingested", "parsed", "validated"]
        cards = self.knowledge_base.retrieve(drawing)
        work_item_id = f"process_{drawing.source_fingerprint[:16]}"
        if not cards:
            transitions.append("failed_closed")
            return WorkbenchResult(
                work_item_id=work_item_id,
                state="failed_closed",
                transitions=tuple(transitions),
                drawing_id=drawing.drawing_id,
                revision=drawing.revision,
                operations=(),
                citations=(),
                human_review_required=True,
                production_write_allowed=False,
                fail_closed_reason="process_knowledge_unavailable_or_no_match",
                input_fingerprint=drawing.source_fingerprint,
                plan_fingerprint=fingerprint({"drawing": drawing.drawing_id, "reason": "no_match"}),
            )
        transitions.extend(["knowledge_retrieved", "process_planned", "human_review_required"])
        operations = tuple(dict.fromkeys(operation for card in cards for operation in card.operations))
        knowledge_fingerprint = self.knowledge_base.cards_fingerprint(cards)
        plan_fingerprint = fingerprint(
            {
                "drawing_id": drawing.drawing_id,
                "revision": drawing.revision,
                "input_fingerprint": drawing.source_fingerprint,
                "knowledge_fingerprint": knowledge_fingerprint,
                "operations": operations,
                "production_write_allowed": False,
            }
        )
        return WorkbenchResult(
            work_item_id=work_item_id,
            state="human_review_required",
            transitions=tuple(transitions),
            drawing_id=drawing.drawing_id,
            revision=drawing.revision,
            operations=operations,
            citations=tuple(self.knowledge_base.citation(card) for card in cards),
            human_review_required=True,
            production_write_allowed=False,
            fail_closed_reason=None,
            input_fingerprint=drawing.source_fingerprint,
            plan_fingerprint=plan_fingerprint,
        )

