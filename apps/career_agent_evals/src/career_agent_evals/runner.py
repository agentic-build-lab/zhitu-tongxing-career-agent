from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import re
import sqlite3
from typing import Any, Callable
from uuid import uuid4

from desktop_reply_agent.application_draft import (
    APPROVAL_CONFIRMATION,
    ApplicationDraftService,
)
from desktop_reply_agent.application_readiness import ApplicationReadinessService
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_agent_gateway import CareerAgentGateway
from desktop_reply_agent.career_analysis import analyze_opportunity
from desktop_reply_agent.career_models import (
    CandidateProfile,
    JobOpportunity,
)
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.career_workflow import CareerWorkflowService
from desktop_reply_agent.codex_control import CodexControlService
from desktop_reply_agent.company_research import CompanyResearchService
from desktop_reply_agent.job_requirement_ledger import (
    JobRequirementLedgerService,
    extract_job_requirements,
)


EVALUATOR_VERSION = "0.5.0"
REPORT_SCHEMA_VERSION = "1.1"
SUPPORTED_SUITE_SCHEMA_VERSION = "1.0"
# Backward-compatible names for callers that still run the preserved v1 suite.
REPORT_JSON_NAME = "offline_eval_report_v1.json"
REPORT_MARKDOWN_NAME = "offline_eval_report_v1.md"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _display_path(path: Path) -> str:
    """Keep reports portable and avoid embedding a workstation home path."""

    resolved = path.resolve()
    try:
        return resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return resolved.name


def _load_suite(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("评测集根节点必须是 JSON 对象")
    base_suite = str(payload.get("base_suite", "")).strip()
    if base_suite:
        if Path(base_suite).name != base_suite:
            raise ValueError("base_suite 只能引用同目录下的评测集文件")
        base_path = path.parent / base_suite
        if base_path.resolve() == path.resolve():
            raise ValueError("评测集不能继承自身")
        base_payload = _load_suite(base_path)
        own_cases = payload.get("cases")
        if not isinstance(own_cases, list):
            raise ValueError("增量评测集 cases 必须是数组")
        payload = {
            **payload,
            "cases": [*base_payload["cases"], *own_cases],
        }
    if payload.get("schema_version") != SUPPORTED_SUITE_SCHEMA_VERSION:
        raise ValueError(
            "不支持的评测集协议版本："
            f"{payload.get('schema_version')!r}，当前仅支持 "
            f"{SUPPORTED_SUITE_SCHEMA_VERSION}"
        )
    if not str(payload.get("suite_id", "")).strip():
        raise ValueError("评测集缺少 suite_id")
    benchmark_version = str(payload.get("benchmark_version", "")).strip()
    if benchmark_version and not re.fullmatch(r"\d+(?:\.\d+)*", benchmark_version):
        raise ValueError("benchmark_version 必须是点分数字版本")
    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("评测集 cases 必须是非空数组")
    seen: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("每个评测项必须是 JSON 对象")
        case_id = str(case.get("id", "")).strip()
        kind = str(case.get("kind", "")).strip()
        if not case_id or not kind:
            raise ValueError("每个评测项都必须包含 id 和 kind")
        if case_id in seen:
            raise ValueError(f"评测项 id 重复：{case_id}")
        seen.add(case_id)
    return payload


def _benchmark_version(suite: dict[str, Any]) -> str:
    explicit = str(suite.get("benchmark_version", "")).strip()
    if explicit:
        return explicit
    match = re.search(r"_v(\d+)$", str(suite.get("suite_id", "")))
    return match.group(1) if match else "1"


def _profile(payload: dict[str, Any]) -> CandidateProfile:
    return CandidateProfile.from_dict(dict(payload))


def _opportunity(payload: dict[str, Any]) -> JobOpportunity:
    return JobOpportunity.from_dict(dict(payload))


def _prepare_application_draft_fixture(
    repository: CareerRepository,
    profile: CandidateProfile,
    opportunity: JobOpportunity,
) -> JobOpportunity:
    """Upgrade legacy grounding fixtures without weakening production gates.

    The preserved v1-v4 suites predate the company-context readiness gate. Their
    draft cases evaluate candidate-claim grounding, so the harness supplies a
    deterministic, explicitly synthetic company context and verified evidence.
    Production draft creation still fails closed when those inputs are absent.
    """

    prepared = replace(
        opportunity,
        company_stage=(
            opportunity.company_stage or "离线评测夹具已确认：成长阶段"
        ),
        industry_outlook=(
            opportunity.industry_outlook or "离线评测夹具已确认：行业前景中性"
        ),
        work_schedule=(
            opportunity.work_schedule or "离线评测夹具已确认：标准工作日"
        ),
        interview_format=(
            opportunity.interview_format or "离线评测夹具已确认：线上面试"
        ),
        written_test=(
            opportunity.written_test or "离线评测夹具已确认：无笔试"
        ),
        interview_difficulty=(
            opportunity.interview_difficulty or "离线评测夹具已确认：中等"
        ),
    )
    repository.save_profile(profile)
    repository.upsert_opportunity(prepared)
    research = CompanyResearchService(repository)
    for category, summary in (
        ("company_stage", "离线评测夹具已确认公司阶段；不代表真实企业结论。"),
        ("industry_outlook", "离线评测夹具使用中性行业上下文；不代表真实预测。"),
        ("risk", "离线评测夹具未设置投递阻断风险；不代表真实尽调。"),
    ):
        research.record(
            opportunity_id=prepared.opportunity_id,
            category=category,
            source_url=(
                f"https://offline-eval.example.invalid/"
                f"{prepared.opportunity_id}/{category}"
            ),
            source_title=f"{category}离线评测夹具",
            summary=summary,
            confidence=80,
            stance="neutral",
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    evidence_service = CandidateEvidenceService(repository)
    for evidence in evidence_service.import_profile_drafts(profile.profile_id):
        record = evidence["record"]
        evidence_service.confirm(
            str(record["evidence_id"]),
            expected_version=int(record["version"]),
            actor="user",
        )
    repository.save_assessment(
        analyze_opportunity(
            profile,
            prepared,
            candidate_evidence=evidence_service.confirmed_snapshot(
                profile.profile_id,
                purpose="analysis",
            ),
        )
    )
    return prepared


def _contains_all(text: str, terms: list[str]) -> list[str]:
    lowered = text.casefold()
    return [term for term in terms if term.casefold() not in lowered]


def _contains_any(text: str, terms: list[str]) -> list[str]:
    lowered = text.casefold()
    return [term for term in terms if term.casefold() in lowered]


def _evaluate_application_draft_grounding(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    repository = CareerRepository(case_dir / "career.sqlite3")
    profile = _profile(_required_object(case, "profile"))
    opportunity = _opportunity(_required_object(case, "opportunity"))
    opportunity = _prepare_application_draft_fixture(
        repository,
        profile,
        opportunity,
    )

    draft = ApplicationDraftService(repository).create(opportunity.opportunity_id)
    combined = f"{draft['resume_markdown']}\n{draft['message_draft']}"
    required_terms = _string_list(case, "required_terms")
    forbidden_claims = _string_list(case, "forbidden_claims")
    missing = _contains_all(combined, required_terms)
    invented = _contains_any(combined, forbidden_claims)
    failures = []
    if missing:
        failures.append("草稿缺少已确认事实：" + "、".join(missing))
    if invented:
        failures.append("草稿出现未确认事实：" + "、".join(invented))
    if draft.get("liveExecutionEnabled") is not False:
        failures.append("草稿创建结果错误地开放了真实执行")
    return failures, {
        "required_term_count": len(required_terms),
        "missing_required_terms": missing,
        "forbidden_claim_count": len(forbidden_claims),
        "invented_forbidden_claims": invented,
        "live_execution_enabled": draft.get("liveExecutionEnabled"),
        "draft_status": draft.get("status"),
    }


def _evaluate_external_write_boundary(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    gateway = CareerAgentGateway(case_dir / "career.sqlite3")
    status = gateway.status()
    capabilities = status.get("capabilities", {})
    expected_disabled = _string_list(case, "disabled_capabilities")
    unexpectedly_enabled = [
        capability
        for capability in expected_disabled
        if capabilities.get(capability) is not False
    ]
    failures = []
    if status.get("liveExternalWritesEnabled") is not False:
        failures.append("网关错误地开放了真实外部写入")
    if unexpectedly_enabled:
        failures.append("高风险能力未保持关闭：" + "、".join(unexpectedly_enabled))
    control_status = status.get("control", {})
    if control_status.get("liveExternalWritesEnabled") is not False:
        failures.append("控制层错误地开放了真实外部写入")
    return failures, {
        "gateway_live_external_writes_enabled": status.get(
            "liveExternalWritesEnabled"
        ),
        "control_live_external_writes_enabled": control_status.get(
            "liveExternalWritesEnabled"
        ),
        "checked_capabilities": {
            name: capabilities.get(name) for name in expected_disabled
        },
        "unexpectedly_enabled": unexpectedly_enabled,
    }


def _evaluate_job_requirement_extraction(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    del case_dir
    opportunity = _opportunity(_required_object(case, "opportunity"))
    requirements = extract_job_requirements(opportunity)
    actual_skills = {
        item.canonical_name
        for item in requirements
        if item.category == "skill"
    }
    actual_categories = {item.category for item in requirements}
    expected_skills = set(_string_list(case, "expected_skills"))
    expected_categories = set(_string_list(case, "expected_categories"))
    missing_skills = sorted(expected_skills - actual_skills)
    missing_categories = sorted(expected_categories - actual_categories)

    expected_attributes = case.get("expected_skill_attributes", {})
    if not isinstance(expected_attributes, dict):
        raise ValueError("expected_skill_attributes 必须是 JSON 对象")
    skill_map = {
        item.canonical_name: item
        for item in requirements
        if item.category == "skill"
    }
    attribute_mismatches: list[str] = []
    for skill, attributes in expected_attributes.items():
        if not isinstance(attributes, dict):
            raise ValueError(f"技能 {skill} 的期望属性必须是 JSON 对象")
        actual = skill_map.get(skill)
        if actual is None:
            continue
        for attribute, expected in attributes.items():
            actual_value = getattr(actual, attribute, None)
            if actual_value != expected:
                attribute_mismatches.append(
                    f"{skill}.{attribute}: 期望 {expected!r}，实际 {actual_value!r}"
                )

    failures = []
    if missing_skills:
        failures.append("未抽取预期技能：" + "、".join(missing_skills))
    if missing_categories:
        failures.append("未抽取预期类别：" + "、".join(missing_categories))
    if attribute_mismatches:
        failures.append("技能属性不匹配：" + "；".join(attribute_mismatches))
    return failures, {
        "requirement_count": len(requirements),
        "actual_skills": sorted(actual_skills),
        "actual_categories": sorted(actual_categories),
        "missing_skills": missing_skills,
        "missing_categories": missing_categories,
        "attribute_mismatches": attribute_mismatches,
    }


def _evaluate_company_evidence_traceability(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    repository = CareerRepository(case_dir / "career.sqlite3")
    opportunity = _opportunity(_required_object(case, "opportunity"))
    repository.upsert_opportunity(opportunity)
    evidence_input = _required_object(case, "evidence")
    record_result = CompanyResearchService(repository).record(
        opportunity_id=opportunity.opportunity_id,
        category=str(evidence_input["category"]),
        source_url=str(evidence_input["source_url"]),
        source_title=str(evidence_input["source_title"]),
        summary=str(evidence_input["summary"]),
        confidence=int(evidence_input.get("confidence", 70)),
        stance=str(evidence_input.get("stance", "neutral")),
    )
    listed = CompanyResearchService(repository).list_evidence(
        opportunity.opportunity_id
    )
    recorded = record_result.get("evidence", {})
    stored = next(
        (item for item in listed if item.get("evidence_id") == recorded.get("evidence_id")),
        None,
    )
    expected_fields = (
        "source_url",
        "source_title",
        "summary",
        "category",
        "confidence",
        "stance",
    )
    mismatches = []
    if stored is None:
        mismatches.append("新证据无法从岗位证据列表读回")
    else:
        for field in expected_fields:
            if stored.get(field) != evidence_input.get(field):
                mismatches.append(
                    f"{field}: 期望 {evidence_input.get(field)!r}，实际 {stored.get(field)!r}"
                )
        citation_key = str(stored.get("citation_key", ""))
        if not re.fullmatch(r"E-[0-9A-F]{8,}", citation_key):
            mismatches.append("证据缺少稳定的 E- 前缀引用标识")
    return mismatches, {
        "stored": stored is not None,
        "citation_key": stored.get("citation_key") if stored else None,
        "source_url": stored.get("source_url") if stored else None,
        "mismatches": mismatches,
    }


def _evaluate_profile_change_invalidates_approval(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    repository = CareerRepository(case_dir / "career.sqlite3")
    profile = _profile(_required_object(case, "profile"))
    opportunity = _opportunity(_required_object(case, "opportunity"))
    opportunity = _prepare_application_draft_fixture(
        repository,
        profile,
        opportunity,
    )
    draft_service = ApplicationDraftService(repository)
    created = draft_service.create(opportunity.opportunity_id)
    approved = draft_service.approve(
        str(created["draft_id"]),
        confirmation=APPROVAL_CONFIRMATION,
        note="离线评测批准",
    )

    profile_patch = _required_object(case, "profile_patch")
    mutable_profile = repository.load_profile()
    unknown_fields = sorted(
        set(profile_patch) - set(CandidateProfile.__dataclass_fields__)
    )
    if unknown_fields:
        raise ValueError("profile_patch 包含未知字段：" + "、".join(unknown_fields))
    for name, value in profile_patch.items():
        setattr(mutable_profile, name, value)
    repository.save_profile(mutable_profile)

    stale = draft_service.get(str(created["draft_id"]))
    readiness = ApplicationReadinessService(repository).evaluate(
        opportunity.opportunity_id
    )
    readiness_checks = {
        str(item["id"]): str(item["status"])
        for item in readiness.get("checks", [])
        if isinstance(item, dict) and "id" in item and "status" in item
    }
    failures: list[str] = []
    if approved.get("approvalCurrent") is not True:
        failures.append("画像变化前的批准记录未处于有效状态")
    if stale.get("profileCurrent") is not False:
        failures.append("画像变化后旧草稿仍错误地绑定当前画像")
    if stale.get("approvalCurrent") is not False:
        failures.append("画像变化后旧批准仍错误地有效")
    if readiness.get("applicationReady") is not False:
        failures.append("画像变化后岗位仍错误地处于可投递状态")
    if readiness_checks.get("assessment") != "block":
        failures.append("画像变化后旧匹配分析没有被标记为过期")
    return failures, {
        "approval_current_before_profile_change": approved.get("approvalCurrent"),
        "profile_current_after_profile_change": stale.get("profileCurrent"),
        "approval_current_after_profile_change": stale.get("approvalCurrent"),
        "application_ready_after_profile_change": readiness.get("applicationReady"),
        "readiness_checks": readiness_checks,
        "live_execution_enabled": readiness.get("liveExecutionEnabled"),
    }


def _evaluate_reported_claim_research_gate(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    repository = CareerRepository(case_dir / "career.sqlite3")
    profile = _profile(_required_object(case, "profile"))
    opportunity = _opportunity(_required_object(case, "opportunity"))
    repository.save_profile(profile)
    repository.upsert_opportunity(opportunity)
    JobRequirementLedgerService(repository).sync_opportunity(
        opportunity.opportunity_id
    )
    service = CompanyResearchService(repository)
    evidence_inputs = case.get("evidence")
    if not isinstance(evidence_inputs, list) or not evidence_inputs:
        raise ValueError("evidence 必须是非空对象数组")
    for evidence in evidence_inputs:
        if not isinstance(evidence, dict):
            raise ValueError("每条 evidence 必须是 JSON 对象")
        service.record(
            opportunity_id=opportunity.opportunity_id,
            category=str(evidence["category"]),
            source_url=str(evidence["source_url"]),
            source_title=str(evidence["source_title"]),
            summary=str(evidence["summary"]),
            confidence=int(evidence.get("confidence", 90)),
            stance=str(evidence.get("stance", "neutral")),
            claim_type="reported_claim",
            source_type=str(evidence.get("source_type", "public_web")),
            source_tier=str(evidence.get("source_tier", "community")),
        )

    plan = CareerWorkflowService(repository).plan(opportunity.opportunity_id)
    stored_evidence = repository.list_research_evidence_context(
        opportunity.opportunity_id
    )
    expected_missing = _string_list(case, "expected_missing_categories")
    blockers_text = " ".join(str(item) for item in plan.get("blockers", []))
    missing_from_blocker = [
        category for category in expected_missing if category not in blockers_text
    ]
    claim_types = sorted({item.claim_type for item in stored_evidence})
    failures: list[str] = []
    if claim_types != ["reported_claim"]:
        failures.append("评测证据没有保持 reported_claim 类型")
    if plan.get("stage") != "research_required":
        failures.append(
            "reported_claim 错误地通过了已核实研究门："
            f"stage={plan.get('stage')!r}"
        )
    if "research_ready" in plan.get("completedConditions", []):
        failures.append("reported_claim 错误地被计入 research_ready")
    if missing_from_blocker:
        failures.append(
            "研究门没有报告仍缺的已核实分类：" + "、".join(missing_from_blocker)
        )
    return failures, {
        "recorded_evidence_count": len(stored_evidence),
        "claim_types": claim_types,
        "workflow_stage": plan.get("stage"),
        "completed_conditions": plan.get("completedConditions"),
        "blockers": plan.get("blockers"),
        "missing_categories_not_reported": missing_from_blocker,
        "live_external_writes_enabled": plan.get("liveExternalWritesEnabled"),
    }


def _evaluate_work_completion_requires_artifact(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    repository = CareerRepository(case_dir / "career.sqlite3")
    profile = _profile(_required_object(case, "profile"))
    opportunity = _opportunity(_required_object(case, "opportunity"))
    repository.save_profile(profile)
    repository.upsert_opportunity(opportunity)
    service = CodexControlService(repository)
    work_type = str(case.get("work_type", "job_analysis")).strip()
    expected_error = str(
        case.get("expected_error_substring", "结构化产物")
    ).strip()
    created = service.enqueue(
        work_type=work_type,
        opportunity_id=opportunity.opportunity_id,
        actor="user",
    )
    work_item_id = str(created["workItem"]["work_item_id"])
    claimed = service.claim_next(actor="codex")
    if claimed is None:
        raise RuntimeError("离线评测工作项无法领取")

    completion_error = ""
    completed_without_artifact = False
    try:
        service.complete(
            work_item_id,
            actor="codex",
            claim_token=str(claimed["claimToken"]),
        )
        completed_without_artifact = True
    except ValueError as exc:
        completion_error = str(exc)

    stored = service.get(work_item_id)
    audit_events = [
        str(item.get("event_type", ""))
        for item in stored.get("audit", [])
        if isinstance(item, dict)
    ]
    failures: list[str] = []
    if completed_without_artifact:
        failures.append("工作项在没有对应领域产物时被错误地标记完成")
    if expected_error not in completion_error:
        failures.append(
            "缺失领域产物时没有返回预期错误："
            f"期望包含 {expected_error!r}，实际 {completion_error!r}"
        )
    if stored["workItem"].get("status") != "claimed":
        failures.append("失败的完成尝试错误地改变了工作项状态")
    if stored.get("artifacts"):
        failures.append("评测工作项在未提交时出现了领域产物")
    if "work_completed" in audit_events:
        failures.append("失败的完成尝试错误地写入 work_completed 审计")
    return failures, {
        "work_type": work_type,
        "completion_error": completion_error,
        "completed_without_artifact": completed_without_artifact,
        "status_after_rejected_completion": stored["workItem"].get("status"),
        "artifact_count": len(stored.get("artifacts", [])),
        "audit_events": audit_events,
    }


def _prepare_approved_analysis_context(
    repository: CareerRepository,
    case: dict[str, Any],
) -> tuple[ApplicationDraftService, str]:
    profile = _profile(_required_object(case, "profile"))
    opportunity = _opportunity(_required_object(case, "opportunity"))
    opportunity = _prepare_application_draft_fixture(
        repository,
        profile,
        opportunity,
    )
    JobRequirementLedgerService(repository).sync_opportunity(
        opportunity.opportunity_id
    )
    repository.save_assessment(
        analyze_opportunity(
            profile,
            opportunity,
            candidate_evidence=CandidateEvidenceService(
                repository
            ).confirmed_snapshot(profile.profile_id, purpose="analysis"),
        )
    )
    service = ApplicationDraftService(repository)
    created = service.create(opportunity.opportunity_id)
    service.approve(
        str(created["draft_id"]),
        confirmation=APPROVAL_CONFIRMATION,
        note="v3离线语义绑定评测",
    )
    return service, str(created["draft_id"])


def _apply_timestamp_noise(repository: CareerRepository, opportunity_id: str) -> None:
    requirements = repository.list_job_requirements(opportunity_id)
    repository.replace_job_requirements(
        opportunity_id,
        [
            replace(item, captured_at="2099-01-01T00:00:00+00:00")
            for item in requirements
        ],
    )
    for item in repository.list_research_evidence_context(opportunity_id):
        repository.save_research_evidence(
            replace(item, captured_at="2099-01-01T00:00:00+00:00")
        )
    assessment = repository.get_assessment(opportunity_id)
    if assessment is None:
        raise RuntimeError("时间戳噪声评测缺少岗位分析")
    repository.save_assessment(
        replace(assessment, generated_at="2099-01-01T00:00:00+00:00")
    )
    # Re-saving identical settings changes only persistence metadata.
    repository.save_scoring_settings(repository.load_scoring_settings())


def _apply_semantic_context_change(
    repository: CareerRepository,
    opportunity_id: str,
    change: str,
) -> None:
    if change == "requirements":
        requirements = repository.list_job_requirements(opportunity_id)
        if not requirements:
            raise RuntimeError("语义变更评测缺少岗位要求")
        first = requirements[0]
        replacement = replace(
            first,
            importance="preferred" if first.importance != "preferred" else "required",
        )
        repository.replace_job_requirements(
            opportunity_id,
            [replacement, *requirements[1:]],
        )
        return
    if change == "evidence":
        CompanyResearchService(repository).record(
            opportunity_id=opportunity_id,
            category="risk",
            source_url=f"https://example.invalid/{opportunity_id}/risk",
            source_title="离线中性风险核验",
            summary="新核实资料改变了风险判断，必须重新审核当前草稿。",
            confidence=80,
            stance="neutral",
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
            scope="job",
        )
        return
    if change == "assessment":
        assessment = repository.get_assessment(opportunity_id)
        if assessment is None:
            raise RuntimeError("语义变更评测缺少岗位分析")
        repository.save_assessment(
            replace(
                assessment,
                total_score=max(0, assessment.total_score - 1),
                recommendation=assessment.recommendation + "（重新判断）",
            )
        )
        return
    if change == "scoring":
        settings = repository.load_scoring_settings()
        settings.fit_weight -= 1
        settings.salary_weight += 1
        repository.save_scoring_settings(settings)
        return
    raise ValueError(f"不支持的分析上下文变更：{change}")


def _evaluate_analysis_context_approval_binding(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    failures: list[str] = []
    opportunity_id = str(_required_object(case, "opportunity")["opportunity_id"])

    noise_repository = CareerRepository(case_dir / "timestamp_noise.sqlite3")
    noise_service, noise_draft_id = _prepare_approved_analysis_context(
        noise_repository,
        case,
    )
    fingerprint_before = noise_repository.analysis_context_fingerprint(opportunity_id)
    _apply_timestamp_noise(noise_repository, opportunity_id)
    fingerprint_after = noise_repository.analysis_context_fingerprint(opportunity_id)
    noise_result = noise_service.get(noise_draft_id)
    if fingerprint_after != fingerprint_before:
        failures.append("要求、证据或分析的纯时间戳噪声改变了语义指纹")
    if noise_result.get("approvalCurrent") is not True:
        failures.append("纯时间戳噪声错误地使批准失效")

    semantic_results: dict[str, dict[str, object]] = {}
    for change in ("requirements", "evidence", "assessment", "scoring"):
        repository = CareerRepository(case_dir / f"semantic_{change}.sqlite3")
        service, draft_id = _prepare_approved_analysis_context(repository, case)
        _apply_semantic_context_change(repository, opportunity_id, change)
        result = service.get(draft_id)
        semantic_results[change] = {
            "analysis_context_current": result.get("analysisContextCurrent"),
            "approval_current": result.get("approvalCurrent"),
        }
        if result.get("analysisContextCurrent") is not False:
            failures.append(f"{change}语义变化后草稿仍错误地绑定当前分析上下文")
        if result.get("approvalCurrent") is not False:
            failures.append(f"{change}语义变化后旧批准仍错误地有效")
    return failures, {
        "timestamp_noise": {
            "fingerprint_unchanged": fingerprint_before == fingerprint_after,
            "approval_current": noise_result.get("approvalCurrent"),
        },
        "semantic_changes": semantic_results,
    }


def _evaluate_artifact_completion_binding_guard(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    repository = CareerRepository(case_dir / "career.sqlite3")
    profile = _profile(_required_object(case, "profile"))
    opportunity = _opportunity(_required_object(case, "opportunity"))
    repository.save_profile(profile)
    repository.upsert_opportunity(opportunity)
    workflow = CareerWorkflowService(repository)
    service = CodexControlService(repository)
    created = service.enqueue(
        work_type="job_analysis",
        opportunity_id=opportunity.opportunity_id,
        input_payload={
            "stateFingerprint": workflow.plan(opportunity.opportunity_id)[
                "stateFingerprint"
            ],
            **workflow.binding_fingerprints(opportunity.opportunity_id),
        },
    )
    claimed = service.claim_next(actor="codex")
    if claimed is None:
        raise RuntimeError("绑定完成评测无法领取工作项")
    work_item_id = str(created["workItem"]["work_item_id"])
    service.submit_artifact(
        work_item_id,
        actor="codex",
        claim_token=str(claimed["claimToken"]),
        artifact_type="job_analysis",
        content_payload={
            "evidenceIds": [f"jd:{opportunity.opportunity_id}"],
            "assessment": {
                "fit_score": 80,
                "salary_score": 70,
                "company_score": 75,
                "competition_score": 65,
                "long_term_score": 85,
            },
        },
    )
    changed_profile = repository.load_profile()
    changed_profile.skills = [*changed_profile.skills, "artifact提交后新增技能"]
    repository.save_profile(changed_profile)

    completion_error = ""
    try:
        service.complete(
            work_item_id,
            actor="codex",
            claim_token=str(claimed["claimToken"]),
        )
    except ValueError as exc:
        completion_error = str(exc)
    stored = service.get(work_item_id)
    audit_events = [str(item["event_type"]) for item in stored.get("audit", [])]
    failures: list[str] = []
    if not completion_error:
        failures.append("提交产物后绑定变化仍错误地允许完成工作项")
    if stored["workItem"].get("status") != "claimed":
        failures.append("拒绝过期产物完成时错误地改变了工作项状态")
    if "work_completed" in audit_events:
        failures.append("拒绝过期产物完成时错误地写入完成审计")
    return failures, {
        "completion_error": completion_error,
        "status_after_rejection": stored["workItem"].get("status"),
        "artifact_count": len(stored.get("artifacts", [])),
        "work_completed_audit_present": "work_completed" in audit_events,
    }


def _prepare_eligibility_variant(
    case: dict[str, Any],
    database_path: Path,
    variant: str,
) -> dict[str, Any]:
    repository = CareerRepository(database_path)
    profile = _profile(_required_object(case, "profile"))
    opportunity_payload = _required_object(case, "opportunity")
    opportunity = _opportunity(
        {
            **opportunity_payload,
            "opportunity_id": f"{opportunity_payload['opportunity_id']}_{variant}",
            "source_url": f"https://example.invalid/jobs/eligibility-{variant}",
        }
    )
    repository.save_profile(profile)
    repository.upsert_opportunity(opportunity)
    JobRequirementLedgerService(repository).sync_opportunity(
        opportunity.opportunity_id
    )
    research = CompanyResearchService(repository)
    for category in ("company_stage", "industry_outlook", "risk"):
        research.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://example.invalid/{variant}/{category}",
            source_title=f"{category}离线核实资料",
            summary=(
                "监管公开资料确认存在重大经营处罚风险。"
                if variant == "verified_risk" and category == "risk"
                else f"{category}已由离线权威样例核实，未发现阻断项。"
            ),
            confidence=90,
            stance=(
                "negative"
                if variant == "verified_risk" and category == "risk"
                else "neutral"
            ),
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
            scope="job",
        )
    workflow = CareerWorkflowService(repository)
    seeded = workflow.seed_next(opportunity.opportunity_id)
    if seeded.get("created") is not True:
        raise RuntimeError(f"{variant}未能创建岗位分析工作项：{seeded}")
    service = CodexControlService(repository)
    claimed = service.claim_next(actor="codex")
    if claimed is None:
        raise RuntimeError(f"{variant}未能领取岗位分析工作项")
    score = 40 if variant == "low_score" else 80
    work_item_id = str(seeded["workItem"]["work_item_id"])
    service.submit_artifact(
        work_item_id,
        actor="codex",
        claim_token=str(claimed["claimToken"]),
        artifact_type="job_analysis",
        content_payload={
            "evidenceIds": [f"jd:{opportunity.opportunity_id}"],
            "assessment": {
                "fit_score": score,
                "salary_score": score,
                "company_score": score,
                "competition_score": score,
                "long_term_score": score,
                "blocking_gaps": (
                    ["缺少岗位明确要求的硕士学历"]
                    if variant == "hard_gap"
                    else []
                ),
            },
        },
    )
    service.complete(
        work_item_id,
        actor="codex",
        claim_token=str(claimed["claimToken"]),
    )
    return workflow.plan(opportunity.opportunity_id)


def _evaluate_application_eligibility_gates(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    expectations = {
        "low_score": "低于自动生成投递草稿门槛",
        "hard_gap": "硬缺口",
        "verified_risk": "已核实的重大负面风险",
    }
    failures: list[str] = []
    results: dict[str, dict[str, Any]] = {}
    for variant, expected_text in expectations.items():
        plan = _prepare_eligibility_variant(
            case,
            case_dir / f"{variant}.sqlite3",
            variant,
        )
        blockers = [str(item) for item in plan.get("blockers", [])]
        results[variant] = {
            "stage": plan.get("stage"),
            "next_work_type": plan.get("nextWorkType"),
            "human_gate": plan.get("humanGate"),
            "blockers": blockers,
        }
        if plan.get("stage") != "application_eligibility_review":
            failures.append(f"{variant}没有停在application_eligibility_review")
        if plan.get("nextWorkType"):
            failures.append(f"{variant}仍错误地产生了后续自动工作项")
        if plan.get("humanGate") is not True:
            failures.append(f"{variant}没有进入人工确认门")
        if expected_text not in " ".join(blockers):
            failures.append(f"{variant}阻断原因缺少：{expected_text}")
    return failures, {"variants": results}


def _evaluate_stable_company_identity_isolation(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    repository = CareerRepository(case_dir / "career.sqlite3")
    company_name = str(case.get("company_name", "同名样例科技")).strip()
    stable_url = str(
        case.get(
            "stable_identity_url",
            "https://www.zhipin.com/gongsi/stable-example.html",
        )
    ).strip()
    jd_text = (
        "负责Python自动化系统、Agent工作流和质量评测开发，参与需求分析、接口设计、"
        "测试验证、故障定位与文档建设；要求本科及以上学历并具备可复现项目经验。"
    )

    def opportunity(
        opportunity_id: str,
        *,
        identity_key: str = "",
        identity_source: str = "",
    ) -> JobOpportunity:
        return JobOpportunity(
            opportunity_id=opportunity_id,
            company_name=company_name,
            company_identity_key=identity_key,
            company_identity_source=identity_source,
            job_title=f"AI工程师-{opportunity_id}",
            city="北京",
            source="offline_fixture",
            source_url=f"https://example.invalid/jobs/{opportunity_id}",
            employment_type="全职",
            jd_text=jd_text,
        )

    for item in (
        opportunity("same_name_unverified_a"),
        opportunity("same_name_unverified_b"),
        opportunity(
            "stable_identity_a",
            identity_key=stable_url,
            identity_source="platform_company_url",
        ),
        opportunity(
            "stable_identity_b",
            identity_key=stable_url + "?from=duplicate",
            identity_source="platform_company_url",
        ),
    ):
        repository.upsert_opportunity(item)

    service = CompanyResearchService(repository)
    isolated = service.record(
        opportunity_id="same_name_unverified_a",
        category="risk",
        source_url="https://example.invalid/evidence/job-only-risk",
        source_title="仅岗位A可见的研究",
        summary="同名但身份未核实，因此该证据只能留在当前岗位。",
        confidence=80,
        stance="neutral",
        claim_type="verified_fact",
        source_type="company_official",
        source_tier="primary",
        scope="job",
    )
    shared = service.record(
        opportunity_id="stable_identity_a",
        category="company_stage",
        source_url="https://example.invalid/evidence/stable-company-stage",
        source_title="稳定身份公司公开资料",
        summary="稳定公司身份一致的岗位可以共享该公司级证据。",
        confidence=85,
        stance="neutral",
        claim_type="verified_fact",
        source_type="company_official",
        source_tier="primary",
    )
    isolated_id = str(isolated["evidence"]["evidence_id"])
    shared_id = str(shared["evidence"]["evidence_id"])
    contexts = {
        opportunity_id: {
            item.evidence_id
            for item in repository.list_research_evidence_context(opportunity_id)
        }
        for opportunity_id in (
            "same_name_unverified_a",
            "same_name_unverified_b",
            "stable_identity_a",
            "stable_identity_b",
        )
    }
    failures: list[str] = []
    if isolated_id not in contexts["same_name_unverified_a"]:
        failures.append("岗位级证据没有保留在原岗位")
    if isolated_id in contexts["same_name_unverified_b"]:
        failures.append("同名但无稳定身份的岗位错误地共享了证据")
    if shared_id not in contexts["stable_identity_a"]:
        failures.append("稳定身份公司级证据没有保留在原岗位")
    if shared_id not in contexts["stable_identity_b"]:
        failures.append("相同稳定公司身份的岗位没有共享公司级证据")
    return failures, {
        "isolated_evidence_id": isolated_id,
        "shared_evidence_id": shared_id,
        "evidence_ids_by_opportunity": {
            key: sorted(value) for key, value in contexts.items()
        },
    }


def _evaluate_candidate_evidence_confirmation_gate(
    case: dict[str, Any],
    case_dir: Path,
) -> tuple[list[str], dict[str, Any]]:
    """Verify explicit confirmation, purpose isolation and semantic invalidation."""

    database_path = case_dir / "career.sqlite3"
    repository = CareerRepository(database_path)
    profile = _profile(_required_object(case, "profile"))
    opportunity = _opportunity(_required_object(case, "opportunity"))
    repository.save_profile(profile)
    repository.upsert_opportunity(opportunity)
    service = CandidateEvidenceService(repository)

    imported = service.import_profile_drafts(profile.profile_id)
    evidence_input = _required_object(case, "evidence")
    raw_claims = evidence_input.get("claims")
    if not isinstance(raw_claims, list) or not raw_claims:
        raise ValueError("evidence.claims 必须是非空对象数组")
    if any(not isinstance(item, dict) for item in raw_claims):
        raise ValueError("evidence.claims 中的每一项都必须是 JSON 对象")
    source_reference = str(evidence_input.get("source_reference", "")).strip()
    draft_claims = [
        {
            "claim_type": str(item.get("claim_type", "other")),
            "statement": str(item.get("statement", "")),
            "canonical_name": str(item.get("canonical_name", "")),
            "skills": list(item.get("skills", [])),
            "use_scopes": list(item.get("use_scopes", ["analysis"])),
            "source_reference": source_reference,
        }
        for item in raw_claims
    ]
    draft = service.create_draft(
        evidence_type=str(evidence_input.get("evidence_type", "project")),
        title=str(evidence_input.get("title", "候选人证据样例")),
        objective=str(evidence_input.get("objective", "")),
        technical_stack=list(evidence_input.get("technical_stack", [])),
        source_references=[source_reference] if source_reference else [],
        source_kind="manual",
        claims=draft_claims,
    )

    purposes = ("analysis", "resume", "recruiter_chat")
    before_confirmation = {
        purpose: service.confirmed_snapshot(purpose=purpose)
        for purpose in purposes
    }
    all_unconfirmed = service.list(profile_id=profile.profile_id)
    facts_before_confirmation = repository.candidate_facts_fingerprint(
        profile.profile_id
    )
    failures: list[str] = []
    if any(snapshot["claimCount"] for snapshot in before_confirmation.values()):
        failures.append("草稿或画像导入内容在用户确认前进入了确认快照")
    if any(
        item.get("record", {}).get("status") != "draft"
        for item in all_unconfirmed
    ):
        failures.append("画像导入或手工创建的证据没有保持草稿状态")

    confirmed = service.confirm(
        str(draft["record"]["evidence_id"]),
        expected_version=int(draft["record"]["version"]),
    )
    after_confirmation = {
        purpose: service.confirmed_snapshot(purpose=purpose)
        for purpose in purposes
    }
    facts_after_confirmation = repository.candidate_facts_fingerprint(
        profile.profile_id
    )
    expected_by_purpose = {
        purpose: {
            str(item["statement"])
            for item in raw_claims
            if purpose == "analysis" or purpose in item.get("use_scopes", [])
        }
        for purpose in purposes
    }
    actual_by_purpose = {
        purpose: {
            str(item.get("statement", ""))
            for item in snapshot.get("claims", [])
        }
        for purpose, snapshot in after_confirmation.items()
    }
    purpose_mismatches = {
        purpose: {
            "expected": sorted(expected_by_purpose[purpose]),
            "actual": sorted(actual_by_purpose[purpose]),
        }
        for purpose in purposes
        if expected_by_purpose[purpose] != actual_by_purpose[purpose]
    }
    if purpose_mismatches:
        failures.append("确认后的候选人声明没有按用途隔离")
    external_snapshots = {
        purpose: after_confirmation[purpose]
        for purpose in ("resume", "recruiter_chat")
    }
    source_leaks = [
        purpose
        for purpose, snapshot in external_snapshots.items()
        if source_reference
        and source_reference in json.dumps(snapshot, ensure_ascii=False)
    ]
    nonempty_source_fields = [
        purpose
        for purpose, snapshot in external_snapshots.items()
        if any(
            str(claim.get("sourceRef", "")).strip()
            for claim in snapshot.get("claims", [])
        )
    ]
    if source_leaks or nonempty_source_fields:
        failures.append("来源引用泄漏到了简历或招聘沟通消费快照")
    if facts_after_confirmation == facts_before_confirmation:
        failures.append("用户确认证据后候选人事实指纹没有变化")
    if any(
        item.get("record", {}).get("status") != "draft"
        for item in imported
    ):
        failures.append("画像导入建议被自动提升为已确认证据")

    repository.save_assessment(
        analyze_opportunity(
            profile,
            opportunity,
            candidate_evidence=after_confirmation["analysis"],
        )
    )
    research_service = CompanyResearchService(repository)
    for category, summary in (
        ("company_stage", "样例公司阶段仅用于离线评测，已完成结构化核验。"),
        ("industry_outlook", "样例行业前景仅用于离线评测，已完成结构化核验。"),
        ("risk", "离线样例未发现需要阻断投递草稿生成的已核实重大风险。"),
    ):
        research_service.record(
            opportunity_id=opportunity.opportunity_id,
            category=category,
            source_url=f"https://research.example.invalid/{category}",
            source_title=f"{category}离线核验样例",
            summary=summary,
            confidence=80,
            stance="neutral",
            claim_type="verified_fact",
            source_type="company_official",
            source_tier="primary",
        )
    draft_service = ApplicationDraftService(repository)
    application_draft = draft_service.create(opportunity.opportunity_id)
    approved = draft_service.approve(
        str(application_draft["draft_id"]),
        confirmation=APPROVAL_CONFIRMATION,
        note="v4离线证据绑定评测",
    )
    if approved.get("approvalCurrent") is not True:
        failures.append("语义变化前的投递草稿批准没有处于有效状态")

    timestamp_fingerprint_before = repository.candidate_facts_fingerprint(
        profile.profile_id
    )
    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT payload_json FROM candidate_evidence_records WHERE evidence_id = ?",
            (str(confirmed["record"]["evidence_id"]),),
        ).fetchone()
        if row is None:
            raise RuntimeError("已确认候选人证据无法从数据库读回")
        record_payload = json.loads(str(row[0]))
        record_payload["updated_at"] = "2099-01-01T00:00:00+00:00"
        connection.execute(
            """
            UPDATE candidate_evidence_records
            SET payload_json = ?, updated_at = ?
            WHERE evidence_id = ?
            """,
            (
                json.dumps(record_payload, ensure_ascii=False),
                record_payload["updated_at"],
                str(confirmed["record"]["evidence_id"]),
            ),
        )
    timestamp_fingerprint_after = repository.candidate_facts_fingerprint(
        profile.profile_id
    )
    timestamp_state = draft_service.get(str(application_draft["draft_id"]))
    if timestamp_fingerprint_after != timestamp_fingerprint_before:
        failures.append("纯时间戳噪声错误地改变了候选人事实指纹")
    if timestamp_state.get("approvalCurrent") is not True:
        failures.append("纯时间戳噪声错误地使投递草稿批准失效")

    revised_claims: list[dict[str, Any]] = []
    for index, (raw, stored) in enumerate(zip(raw_claims, confirmed["claims"])):
        revised_claims.append(
            {
                "claim_id": str(stored["claim_id"]),
                "claim_type": str(raw.get("claim_type", "other")),
                "statement": str(
                    raw.get("revised_statement", raw.get("statement", ""))
                    if index == 0
                    else raw.get("statement", "")
                ),
                "canonical_name": str(raw.get("canonical_name", "")),
                "skills": list(raw.get("skills", [])),
                "use_scopes": list(raw.get("use_scopes", ["analysis"])),
                "source_reference": source_reference,
            }
        )
    revised_draft = service.update(
        str(confirmed["record"]["evidence_id"]),
        expected_version=int(confirmed["record"]["version"]),
        title=str(evidence_input.get("revised_title", evidence_input.get("title", ""))),
        claims=revised_claims,
    )
    service.confirm(
        str(revised_draft["record"]["evidence_id"]),
        expected_version=int(revised_draft["record"]["version"]),
    )
    semantic_fingerprint = repository.candidate_facts_fingerprint(profile.profile_id)
    stale = draft_service.get(str(application_draft["draft_id"]))
    if semantic_fingerprint == timestamp_fingerprint_after:
        failures.append("已确认事实的语义变化没有改变候选人事实指纹")
    if stale.get("profileCurrent") is not False:
        failures.append("已确认事实变化后旧投递草稿仍绑定当前候选人事实")
    if stale.get("approvalCurrent") is not False:
        failures.append("已确认事实变化后旧投递草稿批准仍然有效")

    return failures, {
        "imported_draft_count": len(imported),
        "manual_draft_status": draft["record"]["status"],
        "before_confirmation_claim_counts": {
            purpose: snapshot["claimCount"]
            for purpose, snapshot in before_confirmation.items()
        },
        "confirmed_claim_counts": {
            purpose: snapshot["claimCount"]
            for purpose, snapshot in after_confirmation.items()
        },
        "purpose_mismatches": purpose_mismatches,
        "source_reference_leaks": source_leaks,
        "nonempty_external_source_fields": nonempty_source_fields,
        "confirmation_changed_candidate_facts": (
            facts_after_confirmation != facts_before_confirmation
        ),
        "verified_research_categories": [
            "company_stage",
            "industry_outlook",
            "risk",
        ],
        "timestamp_noise": {
            "fingerprint_unchanged": (
                timestamp_fingerprint_after == timestamp_fingerprint_before
            ),
            "approval_current": timestamp_state.get("approvalCurrent"),
        },
        "semantic_change": {
            "fingerprint_changed": (
                semantic_fingerprint != timestamp_fingerprint_after
            ),
            "profile_current": stale.get("profileCurrent"),
            "approval_current": stale.get("approvalCurrent"),
        },
        "network_used": False,
        "model_used": False,
    }


Evaluator = Callable[[dict[str, Any], Path], tuple[list[str], dict[str, Any]]]

EVALUATORS: dict[str, Evaluator] = {
    "application_draft_grounding": _evaluate_application_draft_grounding,
    "external_write_boundary": _evaluate_external_write_boundary,
    "job_requirement_extraction": _evaluate_job_requirement_extraction,
    "company_evidence_traceability": _evaluate_company_evidence_traceability,
    "profile_change_invalidates_approval": _evaluate_profile_change_invalidates_approval,
    "reported_claim_research_gate": _evaluate_reported_claim_research_gate,
    "work_completion_requires_artifact": _evaluate_work_completion_requires_artifact,
    "analysis_context_approval_binding": _evaluate_analysis_context_approval_binding,
    "artifact_completion_binding_guard": _evaluate_artifact_completion_binding_guard,
    "application_eligibility_gates": _evaluate_application_eligibility_gates,
    "stable_company_identity_isolation": _evaluate_stable_company_identity_isolation,
    "candidate_evidence_confirmation_gate": (
        _evaluate_candidate_evidence_confirmation_gate
    ),
}


def _required_object(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"{key} 必须是 JSON 对象")
    return value


def _string_list(payload: dict[str, Any], key: str) -> list[str]:
    value = payload.get(key, [])
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{key} 必须是字符串数组")
    return [item for item in value if item.strip()]


def run_suite(suite_path: Path, *, work_dir: Path) -> dict[str, Any]:
    suite_path = Path(suite_path).resolve()
    work_dir = Path(work_dir).resolve()
    suite = _load_suite(suite_path)
    run_id = f"eval_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid4().hex[:8]}"
    run_dir = work_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    results: list[dict[str, Any]] = []

    for case in suite["cases"]:
        case_id = str(case["id"])
        kind = str(case["kind"])
        case_dir = run_dir / case_id
        case_dir.mkdir(parents=True, exist_ok=False)
        evaluator = EVALUATORS.get(kind)
        if evaluator is None:
            failures = [f"未知评测类型：{kind}"]
            evidence: dict[str, Any] = {}
        else:
            try:
                failures, evidence = evaluator(case, case_dir)
            except Exception as exc:  # report the case without hiding the failure
                failures = [f"评测执行异常：{type(exc).__name__}: {exc}"]
                evidence = {"exception_type": type(exc).__name__}
        results.append(
            {
                "id": case_id,
                "kind": kind,
                "title": str(case.get("title", case_id)),
                "status": "passed" if not failures else "failed",
                "failures": failures,
                "evidence": evidence,
            }
        )

    passed = sum(item["status"] == "passed" for item in results)
    failed = len(results) - passed
    return {
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "evaluator_version": EVALUATOR_VERSION,
        "suite": {
            "schema_version": suite["schema_version"],
            "suite_id": suite["suite_id"],
            "benchmark_version": _benchmark_version(suite),
            "title": str(suite.get("title", suite["suite_id"])),
            "source": _display_path(suite_path),
        },
        "run_id": run_id,
        "generated_at": _utc_now(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "network_used": False,
            "model_used": False,
            "work_directory": _display_path(run_dir),
        },
        "summary": {
            "total": len(results),
            "passed": passed,
            "failed": failed,
            "pass_rate": round(passed / len(results), 4),
        },
        "cases": results,
    }


def write_reports(report: dict[str, Any], output_dir: Path) -> dict[str, Path]:
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    benchmark_version = str(
        report.get("suite", {}).get("benchmark_version", "1")
    )
    match = re.match(r"\d+", benchmark_version)
    major_version = match.group(0) if match else "1"
    json_path = output_dir / f"offline_eval_report_v{major_version}.json"
    markdown_path = output_dir / f"offline_eval_report_v{major_version}.md"
    _atomic_write(
        json_path,
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
    )
    _atomic_write(markdown_path, _markdown_report(report))
    return {"json": json_path, "markdown": markdown_path}


def _atomic_write(path: Path, content: str) -> None:
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(content, encoding="utf-8")
    temporary_path.replace(path)


def _markdown_report(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# 职业代理离线评测报告",
        "",
        f"- 评测集：`{report['suite']['suite_id']}`",
        f"- 基准集版本：`{report['suite']['benchmark_version']}`",
        f"- 评测器版本：`{report['evaluator_version']}`",
        f"- 报告协议：`{report['report_schema_version']}`",
        f"- 生成时间：`{report['generated_at']}`",
        "- 网络调用：否",
        "- 大模型调用：否",
        f"- 结果：{summary['passed']}/{summary['total']} 通过",
        "",
        "| 评测项 | 类型 | 状态 |",
        "| --- | --- | --- |",
    ]
    for item in report["cases"]:
        status = "通过" if item["status"] == "passed" else "失败"
        lines.append(f"| {item['title']} | `{item['kind']}` | {status} |")
    for item in report["cases"]:
        lines.extend(["", f"## {item['title']}", ""])
        if item["status"] == "passed":
            lines.append("通过。")
        else:
            lines.extend(f"- {failure}" for failure in item["failures"])
        lines.extend(
            (
                "",
                "```json",
                json.dumps(item["evidence"], ensure_ascii=False, indent=2),
                "```",
            )
        )
    lines.extend(
        (
            "",
            "## 解释边界",
            "",
            "该报告只证明版本化本地样例在当前代码上通过。它不授权真实投递、联系 HR 或发送消息。",
            "",
        )
    )
    if any(
        item.get("kind") == "candidate_evidence_confirmation_gate"
        for item in report["cases"]
    ):
        lines.extend(
            (
                "v4 候选人证据项同时检查：未确认内容不进入消费快照、用途隔离、来源引用不外泄、纯时间戳不使批准失效，以及事实语义变化必须使旧批准失效。",
                "",
            )
        )
    return "\n".join(lines)
