from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

from .career_models import opportunity_source_fingerprint
from .career_store import CareerRepository


REQUIRED_QUALITY_CHECKS = frozenset(
    {
        "exactJobCurrent",
        "companyPrimarySources",
        "entityAndRoleRelevance",
        "futureWorkObjectsComplete",
        "candidateSourceAuditComplete",
        "ownershipBounded",
        "multipleEvidenceNonDuplicative",
        "technicalIntersectionVerified",
        "jdEvidenceBehaviorMapped",
        "firstPersonVoice",
        "roleSaliencePrioritized",
        "evidenceCountDisciplined",
        "humanVoicePass",
        "explicitPortfolioScopeHonored",
        "proofProjectBounded",
        "proofProjectFeasibilityAssessed",
        "messageCompanySpecific",
        "messageReadableAndSegmented",
        "externalWriteFalse",
    }
)


def _workspace_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _paragraphs(message: str) -> list[str]:
    return [
        value.strip()
        for value in re.split(r"\n\s*\n", message.strip())
        if value.strip()
    ]


def _valid_payload(
    payload: dict[str, Any],
    *,
    repository: CareerRepository,
    opportunity_id: str,
) -> bool:
    opportunity = repository.get_opportunity(opportunity_id)
    if opportunity is None:
        return False
    target = payload.get("opportunity")
    messages = payload.get("messages")
    checklist = payload.get("qualityChecklist")
    company_evidence = payload.get("companyEvidence")
    selected = (
        payload.get("candidateMapping", {}).get("selectedEvidence")
        if isinstance(payload.get("candidateMapping"), dict)
        else None
    )
    proof_project = payload.get("proofProject")
    message_style = payload.get("messageStyle")
    if not all(
        (
            payload.get("schemaVersion") == 1,
            payload.get("externalWrite") is False,
            isinstance(target, dict),
            isinstance(messages, dict),
            isinstance(checklist, dict),
            isinstance(company_evidence, list),
            isinstance(selected, list),
            isinstance(proof_project, dict),
            isinstance(message_style, dict),
        )
    ):
        return False
    assert isinstance(target, dict)
    assert isinstance(messages, dict)
    assert isinstance(checklist, dict)
    assert isinstance(proof_project, dict)
    assert isinstance(message_style, dict)
    if target.get("opportunityId") != opportunity_id:
        return False
    if target.get("sourceFingerprint") != opportunity_source_fingerprint(opportunity):
        return False
    if target.get("candidateFactsFingerprint") != repository.candidate_facts_fingerprint():
        return False
    if target.get("listingStatus") != "active_public":
        return False
    if any(checklist.get(key) is not True for key in REQUIRED_QUALITY_CHECKS):
        return False
    primary_sources = [
        item
        for item in company_evidence
        if isinstance(item, dict)
        and item.get("sourceTier") == "primary"
        and item.get("evidenceLevel") == "verified_fact"
        and item.get("entityMatch") is True
        and str(item.get("roleRelevance", "")).strip()
    ]
    portfolio_style_explicit = (
        message_style.get("portfolioStyleExplicitlyRequested") is True
    )
    maximum_selected = 4 if portfolio_style_explicit else 2
    if len(primary_sources) < 2 or not 1 <= len(selected) <= maximum_selected:
        return False
    for item in selected:
        if not isinstance(item, dict):
            return False
        if any(
            not isinstance(item.get(field), list) or not item.get(field)
            for field in (
                "jdRequirementIds",
                "technicalIntersections",
                "behavioralProof",
            )
        ):
            return False
    selected_titles = {
        str(item.get("title", "")).strip()
        for item in selected
        if isinstance(item, dict)
    }
    primary_title = str(
        payload.get("candidateMapping", {}).get("primaryEvidenceTitle", "")
    ).strip()
    score_rows = payload.get("candidateMapping", {}).get("selectionScores")
    if (
        not primary_title
        or primary_title not in selected_titles
        or not isinstance(score_rows, list)
    ):
        return False
    score_by_title: dict[str, int] = {}
    primary_decisions = 0
    for row in score_rows:
        if not isinstance(row, dict):
            return False
        title = str(row.get("title", "")).strip()
        total = row.get("total")
        if not title or not isinstance(total, int) or isinstance(total, bool):
            return False
        score_by_title[title] = total
        if row.get("decision") == "selected_primary":
            primary_decisions += 1
            if title != primary_title:
                return False
    if (
        primary_decisions != 1
        or selected_titles.difference(score_by_title)
        or score_by_title.get(primary_title, -1) < max(score_by_title.values())
        and not str(
            payload.get("candidateMapping", {}).get("primaryOverrideReason", "")
        ).strip()
    ):
        return False
    message = str(messages.get("recruiterFirstOutreach", "")).strip()
    disposition = proof_project.get("messageDisposition")
    confidence = proof_project.get("feasibilityConfidence")
    if disposition not in {"include", "withhold"}:
        return False
    if disposition == "include" and confidence != "high":
        return False
    if message_style.get("specificProofProject") != (disposition == "include"):
        return False
    if message_style.get("firstPersonPronoun") != "我" or "我们" in message:
        return False
    if message_style.get("avoidGenericCapabilitySummary") is not True:
        return False
    if any(
        marker in message
        for marker in (
            "这些经历分别体现",
            "这些经历体现",
            "分别体现了",
            "这些实践与",
            "比较有代表性",
        )
    ):
        return False
    if message_style.get("mentionCodex") is False and "Codex" in message:
        return False
    if (
        message_style.get("mentionCareerAgent") is False
        and "候选人职业智能体" in message
    ):
        return False
    if message_style.get("quantifiedTestCounts") is False and (
        re.search(r"\d+\s*项(?:测试|用例)", message)
        or re.search(r"\d+\s*/\s*\d+", message)
    ):
        return False
    maximum_items = message_style.get("maximumExpandedEvidenceItems")
    if (
        not isinstance(maximum_items, int)
        or isinstance(maximum_items, bool)
        or not 1 <= maximum_items <= 4
        or maximum_items > 2 and not portfolio_style_explicit
        or len(selected) > maximum_items
    ):
        return False
    if not isinstance(message_style.get("portfolioStyleExplicitlyRequested"), bool):
        return False
    mention_breadth = message_style.get("mentionPortfolioBreadth")
    if not isinstance(mention_breadth, bool):
        return False
    breadth_markers = ("多款智能体", "多个智能体项目", "多次项目型黑客松")
    if mention_breadth is False and any(marker in message for marker in breadth_markers):
        return False
    if mention_breadth is True and sum(message.count(marker) for marker in breadth_markers) > 2:
        return False
    if message_style.get("avoidInternalAuditLanguage") is not True:
        return False
    if any(
        marker in message
        for marker in (
            "哈希回执",
            "任务状态机",
            "角色边界",
            "审批步骤停在",
            "执行模式",
            "waiting_for_approval",
            "角色权限",
            "Tool访问",
            "Tool 访问",
            "结果回执",
            "审计链路",
            "持续参与推进",
            "相关结果来自合成场景评测",
            "工作流版本",
            "输出工件",
        )
    ):
        return False
    if message_style.get("humanVoiceRequired") is not True:
        return False
    sentences = [
        item.strip()
        for item in re.split(r"[。！？\n]+", message)
        if item.strip()
    ]
    proof_project_explicit = message_style.get("specificProofProject") is True
    maximum_characters = (
        950
        if portfolio_style_explicit and proof_project_explicit
        else 750
        if portfolio_style_explicit
        else 420
    )
    if (
        len(message) > maximum_characters
        or any(
            len(sentence) > (180 if portfolio_style_explicit else 110)
            for sentence in sentences
        )
        or message.count("；") > 1
    ):
        return False
    # The established BOSS portfolio cadence is always four paragraphs:
    # primary system, hackathon artifact, publication, and the canonical
    # verification close.  A named proof project changes the close's content
    # gate, not whether the fourth paragraph may exist.
    maximum_paragraphs = 4 if portfolio_style_explicit else 3
    return 100 <= len(message) <= 1000 and 2 <= len(_paragraphs(message)) <= maximum_paragraphs


def load_current_company_specific_outreach(
    repository: CareerRepository,
    opportunity_id: str,
    *,
    package_directory: Path | None = None,
    live_database_only: bool = True,
) -> dict[str, Any] | None:
    """Return the newest exact-job package that still matches current facts."""

    if live_database_only and repository.path.name.casefold() != "career_center.sqlite3":
        return None
    directory = package_directory or (_workspace_root() / "outputs")
    candidates = sorted(
        directory.glob("*_outreach_package_*.json"),
        key=lambda path: (path.stat().st_mtime_ns, path.name),
        reverse=True,
    )
    for path in candidates:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict) or not _valid_payload(
            payload,
            repository=repository,
            opportunity_id=opportunity_id,
        ):
            continue
        message = str(payload["messages"]["recruiterFirstOutreach"]).strip()
        fingerprint = sha256(path.read_bytes()).hexdigest()
        return {
            "path": str(path.resolve()),
            "fingerprint": fingerprint,
            "message": message,
            "payload": payload,
        }
    return None


def load_current_company_specific_outreach_batch(
    repository: CareerRepository,
    opportunity_ids: set[str],
    *,
    package_directory: Path | None = None,
    live_database_only: bool = True,
) -> dict[str, dict[str, Any]]:
    """Load current exact-job packages with one bounded directory scan.

    The single-item loader intentionally validates every candidate until it
    finds a match.  Repeating that scan for a list of drafts is quadratic in
    the number of packages.  This batch variant reads each file at most once
    and validates only packages whose embedded opportunity id is requested.
    """

    wanted = {value.strip() for value in opportunity_ids if value.strip()}
    if not wanted:
        return {}
    if live_database_only and repository.path.name.casefold() != "career_center.sqlite3":
        return {}
    directory = package_directory or (_workspace_root() / "outputs")
    candidates = sorted(
        directory.glob("*_outreach_package_*.json"),
        key=lambda path: (path.stat().st_mtime_ns, path.name),
        reverse=True,
    )
    results: dict[str, dict[str, Any]] = {}
    for path in candidates:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        target = payload.get("opportunity")
        opportunity_id = (
            str(target.get("opportunityId", "")).strip()
            if isinstance(target, dict)
            else ""
        )
        if (
            opportunity_id not in wanted
            or opportunity_id in results
            or not _valid_payload(
                payload,
                repository=repository,
                opportunity_id=opportunity_id,
            )
        ):
            continue
        message = str(payload["messages"]["recruiterFirstOutreach"]).strip()
        results[opportunity_id] = {
            "path": str(path.resolve()),
            "fingerprint": sha256(path.read_bytes()).hexdigest(),
            "message": message,
            "payload": payload,
        }
        if len(results) == len(wanted):
            break
    return results
