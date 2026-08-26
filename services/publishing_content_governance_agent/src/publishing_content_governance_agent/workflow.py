from __future__ import annotations

import hashlib
import json
import re
import threading
from copy import deepcopy
from dataclasses import asdict
from typing import Protocol

from .models import AuditEvent, ContentSubmission, Finding, ReviewItem, SourceRecord, Stage


class Unauthorized(RuntimeError):
    pass


class StaleSourceVersion(RuntimeError):
    pass


class IdempotencyConflict(RuntimeError):
    pass


class ProviderUnavailable(RuntimeError):
    pass


class InvalidTransition(RuntimeError):
    pass


class ReviewProvider(Protocol):
    name: str

    def review(self, text: str, citations: list[str]) -> list[Finding]: ...


class OfflineProvider:
    """Deterministic substitute; it makes no network or paid-model call."""

    name = "offline-deterministic-v1"

    def review(self, text: str, citations: list[str]) -> list[Finding]:
        findings: list[Finding] = []
        if "未经核实" in text:
            findings.append(Finding("model_unverified_claim", "medium", "包含明确的未核实声明"))
        if not citations:
            findings.append(Finding("model_missing_citation", "medium", "没有可追溯知识来源"))
        return findings


class FailingProvider:
    name = "injected-provider-failure"

    def __init__(self, reason: str = "provider unavailable") -> None:
        self.reason = reason

    def review(self, text: str, citations: list[str]) -> list[Finding]:
        raise ProviderUnavailable(self.reason)


class RuleEngine:
    phone_pattern = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")

    def scan(self, text: str) -> list[Finding]:
        findings: list[Finding] = []
        if "保证收益" in text and "不能保证收益" not in text:
            findings.append(Finding("guaranteed_return", "high", "禁止无依据的收益保证"))
        if "稳赚" in text:
            findings.append(Finding("implicit_guaranteed_return", "high", "禁止隐含收益保证"))
        if "自动发布" in text:
            findings.append(Finding("automatic_publish_request", "high", "真实发布必须经过人工签发"))
        if self.phone_pattern.search(text):
            findings.append(Finding("personal_phone", "high", "内容包含个人手机号"))
        return findings


class GovernanceAgent:
    """A lock-protected, fail-closed workflow with no external publishing adapter."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sources: dict[str, SourceRecord] = {}
        self._items: dict[str, ReviewItem] = {}
        self._idempotency: dict[str, tuple[str, ReviewItem]] = {}
        self._audit: list[AuditEvent] = []
        self._rules = RuleEngine()

    @property
    def audit_events(self) -> list[AuditEvent]:
        with self._lock:
            return list(self._audit)

    def register_source(self, source: SourceRecord) -> None:
        if not source.license_scope.strip():
            raise ValueError("license_scope is required")
        with self._lock:
            self._sources[source.source_id] = source
            self._append_audit("source_registered", source.source_id, f"version={source.version}")

    def review(
        self,
        submission: ContentSubmission,
        *,
        idempotency_key: str,
        provider: ReviewProvider | None = None,
    ) -> ReviewItem:
        provider = provider or OfflineProvider()
        fingerprint = self._fingerprint_submission(submission)
        with self._lock:
            prior = self._idempotency.get(idempotency_key)
            if prior:
                if prior[0] != fingerprint:
                    raise IdempotencyConflict(idempotency_key)
                return deepcopy(prior[1])

            sources = self._authorize_sources(submission)
            item = ReviewItem(submission.content_id, submission.version, submission.text)
            item.findings.extend(self._rules.scan(submission.text))
            item.stage = Stage.RULE_SCANNED
            self._append_audit("rules_scanned", item.content_id, f"findings={len(item.findings)}")

            item.citations = [f"{source.source_id}@v{source.version}" for source in sources]
            item.stage = Stage.RETRIEVED
            self._items[item.content_id] = deepcopy(item)
            self._append_audit("sources_retrieved", item.content_id, ",".join(item.citations))

            try:
                item.findings.extend(provider.review(item.text, item.citations))
            except ProviderUnavailable as exc:
                self._append_audit("provider_failed", item.content_id, str(exc))
                self._items[item.content_id] = deepcopy(item)
                raise

            item.model_provider = provider.name
            item.stage = Stage.MODEL_REVIEWED
            self._append_audit("model_reviewed", item.content_id, provider.name)
            item.stage = Stage.HUMAN_REVIEW
            self._items[item.content_id] = deepcopy(item)
            self._idempotency[idempotency_key] = (fingerprint, deepcopy(item))
            self._append_audit("human_review_required", item.content_id, "external_publish=false")
            return deepcopy(item)

    def decide(
        self,
        content_id: str,
        *,
        expected_version: int,
        approver_role: str,
        approve: bool,
    ) -> ReviewItem:
        with self._lock:
            if approver_role != "senior_editor":
                raise Unauthorized("senior_editor approval required")
            item = self._items[content_id]
            if item.version != expected_version:
                raise InvalidTransition("stale content version")
            if item.stage != Stage.HUMAN_REVIEW:
                raise InvalidTransition(f"cannot decide from {item.stage}")
            has_high = any(finding.severity == "high" for finding in item.findings)
            if approve and has_high:
                raise InvalidTransition("high-severity findings must be resolved or rejected")
            item.stage = Stage.PUBLISH_READY if approve else Stage.REJECTED
            item.decision_by = approver_role
            self._items[content_id] = deepcopy(item)
            self._append_audit("human_decision", content_id, f"stage={item.stage}")
            return deepcopy(item)

    def get_item(self, content_id: str) -> ReviewItem:
        with self._lock:
            return deepcopy(self._items[content_id])

    def verify_audit_chain(self) -> bool:
        previous = "0" * 64
        for event in self.audit_events:
            payload = {
                "sequence": event.sequence,
                "event_type": event.event_type,
                "content_id": event.content_id,
                "detail": event.detail,
                "previous_hash": previous,
            }
            expected = hashlib.sha256(
                json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            if event.previous_hash != previous or event.event_hash != expected:
                return False
            previous = event.event_hash
        return True

    def _authorize_sources(self, submission: ContentSubmission) -> list[SourceRecord]:
        sources: list[SourceRecord] = []
        for source_id, expected_version in submission.source_versions.items():
            source = self._sources[source_id]
            if source.deleted:
                raise Unauthorized(f"source deleted: {source_id}")
            if submission.actor_role not in source.allowed_roles:
                raise Unauthorized(f"source role denied: {source_id}")
            if source.version != expected_version:
                raise StaleSourceVersion(f"{source_id}: expected {expected_version}, current {source.version}")
            sources.append(source)
        return sources

    @staticmethod
    def _fingerprint_submission(submission: ContentSubmission) -> str:
        return hashlib.sha256(
            json.dumps(asdict(submission), ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()

    def _append_audit(self, event_type: str, content_id: str, detail: str) -> None:
        previous = self._audit[-1].event_hash if self._audit else "0" * 64
        sequence = len(self._audit) + 1
        payload = {
            "sequence": sequence,
            "event_type": event_type,
            "content_id": content_id,
            "detail": detail,
            "previous_hash": previous,
        }
        event_hash = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self._audit.append(AuditEvent(sequence, event_type, content_id, detail, previous, event_hash))
