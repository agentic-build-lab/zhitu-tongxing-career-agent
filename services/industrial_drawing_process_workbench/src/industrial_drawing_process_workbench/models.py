from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from typing import Any


class DrawingConflictError(ValueError):
    pass


def fingerprint(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class SourceReference:
    source_path: str
    source_type: str
    locator: str


@dataclass(frozen=True, slots=True)
class Dimension:
    name: str
    nominal_mm: float
    tolerance_mm: float
    reference: SourceReference


@dataclass(frozen=True, slots=True)
class Feature:
    name: str
    value: str
    reference: SourceReference


@dataclass(frozen=True, slots=True)
class DrawingDocument:
    drawing_id: str
    revision: str
    material: str
    dimensions: tuple[Dimension, ...]
    features: tuple[Feature, ...]
    source_paths: tuple[str, ...]
    source_fingerprint: str
    data_boundary: str = "self_authored_synthetic_drawing_only"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ProcessCitation:
    process_id: str
    title: str
    version: str
    source_label: str


@dataclass(frozen=True, slots=True)
class WorkbenchResult:
    work_item_id: str
    state: str
    transitions: tuple[str, ...]
    drawing_id: str
    revision: str
    operations: tuple[str, ...]
    citations: tuple[ProcessCitation, ...]
    human_review_required: bool
    production_write_allowed: bool
    fail_closed_reason: str | None
    input_fingerprint: str
    plan_fingerprint: str
    execution_boundary: str = "mock_connectors_only_no_enterprise_or_machine_control"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

