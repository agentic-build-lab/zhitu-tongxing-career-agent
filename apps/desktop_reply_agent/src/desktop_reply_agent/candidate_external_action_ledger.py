from __future__ import annotations

from collections import Counter
from pathlib import Path
import json

from .candidate_automation_store import CandidateAutomationStore
from .career_store import CareerRepository


class CandidateExternalActionLedgerService:
    """Build a human-readable, read-only ledger of candidate external actions."""

    def __init__(
        self,
        repository: CareerRepository,
        automation_store: CandidateAutomationStore,
    ) -> None:
        self.repository = repository
        self.automation_store = automation_store

    @staticmethod
    def _request_payload(path_value: object) -> dict[str, object]:
        path_text = str(path_value or "").strip()
        if not path_text:
            return {}
        path = Path(path_text)
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _application_message(
        self,
        opportunity_id: str,
        request_path: object,
    ) -> tuple[str, str]:
        request = self._request_payload(request_path)
        draft_id = str(request.get("draftId", "")).strip()
        if draft_id:
            draft = self.repository.get_application_draft(draft_id)
            if draft is not None:
                return draft.message_draft, "bound_request_draft"
        drafts = self.repository.list_application_drafts(opportunity_id)
        if drafts:
            return drafts[0].message_draft, "latest_local_draft"
        return "", "unavailable"

    def snapshot(self, limit: int = 200) -> dict[str, object]:
        bounded_limit = max(1, min(int(limit), 1000))
        entries: list[dict[str, object]] = []

        for item in self.automation_store.list_work_items(bounded_limit):
            opportunity_id = str(item.get("opportunity_id", ""))
            opportunity = self.repository.get_opportunity(opportunity_id)
            message_text, message_source = self._application_message(
                opportunity_id,
                item.get("request_path", ""),
            )
            entries.append(
                {
                    "actionId": str(item.get("work_item_id", "")),
                    "actionKind": "application",
                    "companyName": (
                        opportunity.company_name if opportunity is not None else ""
                    ),
                    "jobTitle": (
                        opportunity.job_title if opportunity is not None else ""
                    ),
                    "opportunityId": opportunity_id,
                    "messageText": message_text,
                    "messageSource": message_source,
                    "status": str(item.get("status", "")),
                    "result": str(
                        item.get("outcome", "") or item.get("last_error", "")
                    ),
                    "createdAt": str(item.get("created_at", "")),
                    "updatedAt": str(item.get("updated_at", "")),
                    "sentAt": str(item.get("completed_at", "")),
                }
            )

        for item in self.automation_store.list_reply_queue(bounded_limit):
            entries.append(
                {
                    "actionId": str(item.get("reply_id", "")),
                    "actionKind": "hr_reply",
                    "companyName": str(item.get("company_name", "")),
                    "jobTitle": str(item.get("job_title", "")),
                    "opportunityId": str(
                        item.get("opportunity_id", "")
                        or item.get("conversation_opportunity_id", "")
                    ),
                    "messageText": str(item.get("reply_text", "")),
                    "messageSource": "bound_reply_queue",
                    "status": str(item.get("status", "")),
                    "result": str(item.get("reason", "")),
                    "createdAt": str(item.get("created_at", "")),
                    "updatedAt": str(item.get("updated_at", "")),
                    "sentAt": str(item.get("sent_at", "")),
                }
            )

        entries.sort(
            key=lambda value: (
                str(value.get("sentAt", ""))
                or str(value.get("updatedAt", ""))
                or str(value.get("createdAt", ""))
            ),
            reverse=True,
        )
        entries = entries[:bounded_limit]
        return {
            "summary": {
                "total": len(entries),
                "byAction": dict(Counter(str(item["actionKind"]) for item in entries)),
                "byStatus": dict(Counter(str(item["status"]) for item in entries)),
            },
            "entries": entries,
        }
