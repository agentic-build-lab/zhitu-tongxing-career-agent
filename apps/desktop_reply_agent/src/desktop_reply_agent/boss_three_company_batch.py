"""Strictly serial, user-authorized BOSS batch helpers.

The module deliberately contains no scheduler and no retry loop.  A new
explicit batch may start again after a pre-write failure, while the stable
per-opportunity action fingerprint keeps confirmed and unknown outcomes
terminal across campaigns, draft refreshes and service restarts.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .boss_desktop_execution import _canonical_hash


_ACTION_MODES = frozenset({"message_only", "apply_then_message"})
_RESTART_POLICY = "new_explicit_batch_may_restart_prewrite_failures_only"


def describe_batch_failure(error: BaseException) -> str:
    detail = " ".join(str(error).split())
    if detail and detail.casefold() != "none":
        return detail
    return f"{type(error).__name__}: {error!r}"


@dataclass(frozen=True, slots=True)
class BossBatchEntry:
    sequence: int
    opportunity_id: str
    company_name: str
    job_title: str
    action_mode: str
    message_path: Path
    message: str


@dataclass(frozen=True, slots=True)
class BossBatchPlan:
    batch_id: str
    restart_policy: str
    entries: tuple[BossBatchEntry, ...]


def stable_external_action_fingerprint(
    opportunity_id: str,
    action_kind: str,
    *,
    message: str = "",
) -> str:
    """Return an outcome-stable key that does not change on a fresh campaign."""

    normalized_kind = action_kind.strip()
    if normalized_kind not in {"application", "hr_message"}:
        raise ValueError("unsupported BOSS batch action kind")
    normalized_message = " ".join(message.split())
    if normalized_kind == "hr_message" and not normalized_message:
        raise ValueError("HR message fingerprint requires exact message text")
    material = "\x1f".join(
        (
            "boss_explicit_serial_batch_v1",
            opportunity_id.strip(),
            normalized_kind,
            sha256(normalized_message.encode("utf-8")).hexdigest()
            if normalized_message
            else "",
        )
    )
    return sha256(material.encode("utf-8")).hexdigest()


def bind_stable_action_fingerprint(
    payload: dict[str, Any],
    *,
    opportunity_id: str,
    action_kind: str,
    message: str = "",
) -> dict[str, Any]:
    """Rebind a generated request to the cross-restart action identity."""

    rebound = deepcopy(payload)
    binding = rebound.get("approvalBinding")
    if not isinstance(binding, dict):
        raise ValueError("BOSS request is missing an approval binding")
    if str(binding.get("opportunityId", "")).strip() != opportunity_id.strip():
        raise ValueError("BOSS request opportunity does not match batch entry")
    if str(binding.get("expectedActionKind", "")).strip() != action_kind.strip():
        raise ValueError("BOSS request action does not match batch entry")
    binding["accessRequestFingerprint"] = stable_external_action_fingerprint(
        opportunity_id,
        action_kind,
        message=message,
    )
    rebound["previewId"] = _canonical_hash(binding)
    return rebound


def load_boss_batch_plan(plan_path: Path, *, workspace_root: Path) -> BossBatchPlan:
    resolved_root = workspace_root.resolve(strict=True)
    payload = json.loads(plan_path.resolve(strict=True).read_text(encoding="utf-8"))
    if payload.get("schemaVersion") != 1:
        raise ValueError("unsupported BOSS batch schema")
    batch_id = str(payload.get("batchId", "")).strip()
    if not batch_id or len(batch_id) > 120:
        raise ValueError("BOSS batch id is missing or too long")
    restart_policy = str(payload.get("restartPolicy", "")).strip()
    if restart_policy != _RESTART_POLICY:
        raise ValueError("BOSS batch restart policy is not fail-closed")
    raw_entries = payload.get("entries")
    declared_count = payload.get("entryCount")
    if declared_count is None:
        declared_count = 3
        legacy_three_company_plan = True
    else:
        legacy_three_company_plan = False
    if (
        not isinstance(declared_count, int)
        or isinstance(declared_count, bool)
        or not 1 <= declared_count <= 5
    ):
        raise ValueError("BOSS batch entryCount must be an integer from 1 to 5")
    if not isinstance(raw_entries, list) or len(raw_entries) != declared_count:
        raise ValueError("BOSS batch entries do not match entryCount")

    entries: list[BossBatchEntry] = []
    opportunity_ids: set[str] = set()
    company_names: set[str] = set()
    for expected_sequence, raw in enumerate(raw_entries, start=1):
        if not isinstance(raw, dict) or raw.get("sequence") != expected_sequence:
            raise ValueError("BOSS batch sequence must be contiguous from 1")
        opportunity_id = str(raw.get("opportunityId", "")).strip()
        company_name = " ".join(str(raw.get("companyName", "")).split())
        job_title = " ".join(str(raw.get("jobTitle", "")).split())
        action_mode = str(raw.get("actionMode", "")).strip()
        if not opportunity_id or not company_name or not job_title:
            raise ValueError("BOSS batch entry is missing identity fields")
        if opportunity_id in opportunity_ids or company_name in company_names:
            raise ValueError("BOSS batch cannot contain duplicate opportunities or companies")
        if action_mode not in _ACTION_MODES:
            raise ValueError("BOSS batch action mode is invalid")
        if legacy_three_company_plan:
            if expected_sequence == 1 and action_mode != "message_only":
                raise ValueError("legacy first BOSS batch entry must be the already-applied message")
            if expected_sequence > 1 and action_mode != "apply_then_message":
                raise ValueError("legacy new BOSS batch entries must apply before messaging")
        relative_message_path = Path(str(raw.get("messageFile", "")).strip())
        if relative_message_path.is_absolute():
            raise ValueError("BOSS batch message paths must be workspace-relative")
        message_path = (resolved_root / relative_message_path).resolve(strict=True)
        try:
            message_path.relative_to(resolved_root)
        except ValueError as exc:
            raise ValueError("BOSS batch message path escapes the workspace") from exc
        if message_path.stat().st_size > 8_192:
            raise ValueError("BOSS batch message file is unexpectedly large")
        message = message_path.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
        if not 1 <= len(message) <= 1_000:
            raise ValueError("BOSS batch message must contain 1 to 1000 characters")
        entries.append(
            BossBatchEntry(
                sequence=expected_sequence,
                opportunity_id=opportunity_id,
                company_name=company_name,
                job_title=job_title,
                action_mode=action_mode,
                message_path=message_path,
                message=message,
            )
        )
        opportunity_ids.add(opportunity_id)
        company_names.add(company_name)
    return BossBatchPlan(
        batch_id=batch_id,
        restart_policy=restart_policy,
        entries=tuple(entries),
    )


def require_official_exact_job_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {
        "zhipin.com",
        "www.zhipin.com",
        "m.zhipin.com",
    }:
        raise ValueError("BOSS batch target must use an official HTTPS exact-job URL")
    if "/job_detail/" not in parsed.path and "/weijd-job/" not in parsed.path:
        raise ValueError("BOSS batch target is not an exact-job URL")


def resolve_verified_action_mode(
    planned_mode: str,
    *,
    already_contacted: bool,
    new_contact_available: bool,
) -> str:
    """Resolve an exact page state without ever repeating an application."""

    if planned_mode == "message_only":
        if already_contacted:
            return "message_only"
        raise ValueError("message-only job is not in an already-contacted state")
    if planned_mode != "apply_then_message":
        raise ValueError("unsupported planned BOSS action mode")
    if already_contacted:
        return "message_only_existing_contact"
    if new_contact_available:
        return "apply_then_message"
    raise ValueError("exact job has neither a new nor an existing contact state")
