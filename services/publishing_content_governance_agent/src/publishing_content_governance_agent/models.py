from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Stage(StrEnum):
    DRAFT = "draft"
    RULE_SCANNED = "rule_scanned"
    RETRIEVED = "retrieved"
    MODEL_REVIEWED = "model_reviewed"
    HUMAN_REVIEW = "human_review"
    PUBLISH_READY = "publish_ready"
    REJECTED = "rejected"


@dataclass(frozen=True)
class SourceRecord:
    source_id: str
    title: str
    text: str
    license_scope: str
    allowed_roles: frozenset[str]
    version: int = 1
    deleted: bool = False


@dataclass(frozen=True)
class ContentSubmission:
    content_id: str
    version: int
    text: str
    actor_role: str
    source_versions: dict[str, int]


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    message: str
    source_id: str = ""


@dataclass
class ReviewItem:
    content_id: str
    version: int
    text: str
    stage: Stage = Stage.DRAFT
    findings: list[Finding] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)
    model_provider: str = ""
    decision_by: str = ""


@dataclass(frozen=True)
class AuditEvent:
    sequence: int
    event_type: str
    content_id: str
    detail: str
    previous_hash: str
    event_hash: str
