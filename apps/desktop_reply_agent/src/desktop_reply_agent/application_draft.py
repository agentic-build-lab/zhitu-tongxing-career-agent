from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from .candidate_evidence import CandidateEvidenceService
from .application_readiness import (
    DRAFT_READY_BLOCKING_CHECK_IDS,
    ApplicationReadinessService,
)
from .career_models import (
    ApplicationDraft,
    application_draft_content_hash,
    opportunity_source_fingerprint,
)
from .career_store import CareerRepository
from .company_specific_outreach import (
    load_current_company_specific_outreach,
    load_current_company_specific_outreach_batch,
)
from .job_requirement_ledger import responsibility_theme_names
from .resume_document_export import render_resume_markdown
from .resume_studio import ResumeStudioService


APPROVAL_CONFIRMATION = "确认批准该岗位投递草稿"
_PACKAGE_UNSET = object()

DOMAIN_EVIDENCE_TERMS = (
    "机器人",
    "智能体",
    "agent",
    "大模型",
    "llm",
    "rag",
    "机器学习",
    "深度学习",
    "模型训练",
    "评测",
    "部署",
    "数据闭环",
    "自动控制",
    "控制算法",
    "自动驾驶",
    "计算机视觉",
    "量化",
    "回测",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rank_confirmed_evidence(text: str, jd_text: str, skills: list[str]) -> str:
    """Reorder confirmed lines for relevance without generating new claims."""
    items = [item.strip() for item in text.splitlines() if item.strip()]
    if len(items) < 2:
        return text.strip()
    jd = jd_text.casefold()
    terms = [skill.casefold() for skill in skills]
    terms.extend(
        term.casefold() for term in DOMAIN_EVIDENCE_TERMS if term.casefold() in jd
    )
    ranked = sorted(
        enumerate(items),
        key=lambda pair: (
            -sum(term in pair[1].casefold() for term in terms),
            pair[0],
        ),
    )
    return "\n".join(item for _, item in ranked)


def _snapshot_claims(snapshot: dict[str, object]) -> list[dict[str, object]]:
    claims = snapshot.get("claims", [])
    return [item for item in claims if isinstance(item, dict)] if isinstance(claims, list) else []


def _claim_lines(
    snapshot: dict[str, object],
    *,
    evidence_types: set[str],
) -> list[str]:
    lines: list[str] = []
    for claim in _snapshot_claims(snapshot):
        if str(claim.get("evidenceType", "")) not in evidence_types:
            continue
        statement = str(claim.get("statement", "")).strip()
        title = str(claim.get("title", "")).strip()
        if not statement:
            continue
        line = f"{title}：{statement}" if title else statement
        if line not in lines:
            lines.append(line)
    return lines


def _claim_skills(snapshot: dict[str, object]) -> list[str]:
    skills: list[str] = []
    for claim in _snapshot_claims(snapshot):
        raw_skills = claim.get("skills", [])
        if isinstance(raw_skills, list):
            skills.extend(str(value).strip() for value in raw_skills if str(value).strip())
        raw_technical_stack = claim.get("technicalStack", [])
        if isinstance(raw_technical_stack, list):
            skills.extend(
                str(value).strip()
                for value in raw_technical_stack
                if str(value).strip()
            )
        if str(claim.get("claimType", "")) == "skill":
            canonical_name = str(claim.get("canonicalName", "")).strip()
            if canonical_name:
                skills.append(canonical_name)
    return list(dict.fromkeys(skills))


def _grounded_company_context(
    repository: CareerRepository,
    opportunity_id: str,
    jd_text: str,
) -> str:
    """Select one concise, verified company fact relevant to the target role."""

    evidence = [
        item
        for item in repository.list_research_evidence_context(opportunity_id)
        if (
            item.category in {"company_overview", "industry_outlook"}
            and item.claim_type == "verified_fact"
            and item.confidence >= 70
            and item.stance != "negative"
            and item.source_url.casefold().startswith("https://")
            and item.summary.strip()
        )
    ]
    if not evidence:
        return ""
    jd = jd_text.casefold()
    relevant_terms = [
        term.casefold()
        for term in DOMAIN_EVIDENCE_TERMS
        if term.casefold() in jd
    ]
    ranked = sorted(
        evidence,
        key=lambda item: (
            -sum(
                term in item.summary.casefold()
                for term in relevant_terms
            ),
            0 if item.source_tier == "primary" else 1,
            -item.confidence,
            item.captured_at,
        ),
    )
    summary = " ".join(ranked[0].summary.split())
    for separator in ("。", "；"):
        boundary = summary.find(separator)
        if 28 <= boundary <= 118:
            summary = summary[:boundary]
            break
    if len(summary) > 118:
        summary = summary[:115].rstrip("，；、 ") + "…"
    return summary.rstrip("。； ")


def _job_focus_terms(
    repository: CareerRepository,
    opportunity_id: str,
) -> list[str]:
    requirements = repository.list_job_requirements(opportunity_id)
    ranked = sorted(
        enumerate(requirements),
        key=lambda item: (
            0 if item[1].importance == "required" else 1,
            0 if item[1].category == "responsibility" else 1,
            item[0],
        ),
    )
    terms: list[str] = []
    for _, requirement in ranked:
        if requirement.category not in {"responsibility", "skill"}:
            continue
        names = (
            responsibility_theme_names(requirement.requirement_text)
            if requirement.category == "responsibility"
            else [requirement.canonical_name.strip()]
        )
        for name in names:
            if name and name not in terms:
                terms.append(name)
    return terms[:3]


_FIRST_OUTREACH_EDUCATION_MARKERS = (
    "学校",
    "院校",
    "本科",
    "硕士",
    "博士",
    "毕业",
    "应届",
    "届生",
)


_FIRST_OUTREACH_OBSOLETE_OR_UNVERIFIED_MARKERS = (
    "913/913",
    "38 类工作流",
    "38类工作流",
    "48 个工具契约",
    "48个工具契约",
    "23 类 Agent",
    "23类 Agent",
    "Devpost 已提交",
    "Devpost提交成功",
)


_KNOWN_PAPER_COVERAGE = {
    "fault diagnosis system for distribution room simulation circuit based on random forest algorithm": "配电室故障诊断",
    "recurrent omnidirectional stereo matching method based on mixture of laplace loss": "全向立体匹配",
    "a survey on deep learning-based medical image registration": "医学图像配准",
}


def _safe_outreach_claims(
    snapshot: dict[str, object],
    *,
    evidence_types: set[str],
) -> list[dict[str, object]]:
    claims: list[dict[str, object]] = []
    for claim in _snapshot_claims(snapshot):
        if str(claim.get("evidenceType", "")) not in evidence_types:
            continue
        title = str(claim.get("title", "")).strip()
        statement = str(claim.get("statement", "")).strip()
        text = f"{title} {statement}"
        if not statement:
            continue
        if any(marker in text for marker in _FIRST_OUTREACH_EDUCATION_MARKERS):
            continue
        if any(
            marker.casefold() in text.casefold()
            for marker in _FIRST_OUTREACH_OBSOLETE_OR_UNVERIFIED_MARKERS
        ):
            continue
        claims.append(claim)
    return claims


def _claim_titles(claims: list[dict[str, object]]) -> list[str]:
    return list(
        dict.fromkeys(
            str(claim.get("title", "")).strip()
            for claim in claims
            if str(claim.get("title", "")).strip()
        )
    )


def _claim_display_lines(claims: list[dict[str, object]]) -> list[str]:
    lines: list[str] = []
    for claim in claims:
        title = str(claim.get("title", "")).strip()
        statement = str(claim.get("statement", "")).strip()
        line = f"{title}：{statement}" if title else statement
        if line and line not in lines:
            lines.append(line)
    return lines


def _hackathon_claim_lines(snapshot: dict[str, object]) -> list[str]:
    markers = ("黑客松", "hackathon", "challenge", "竞赛", "比赛", "proofedge")
    claims = _safe_outreach_claims(snapshot, evidence_types={"other", "project"})
    lines: list[str] = []
    for claim in claims:
        text = (
            str(claim.get("title", ""))
            + " "
            + str(claim.get("statement", ""))
        ).casefold()
        if not any(marker in text for marker in markers):
            continue
        title = str(claim.get("title", "")).strip()
        statement = str(claim.get("statement", "")).strip()
        line = f"{title}：{statement}" if title else statement
        if line and line not in lines:
            lines.append(line)
    return lines


def _paper_coverage(claims: list[dict[str, object]]) -> list[str]:
    coverage: list[str] = []
    for title in _claim_titles(claims):
        topic = _KNOWN_PAPER_COVERAGE.get(title.casefold())
        if topic and topic not in coverage:
            coverage.append(topic)
    return coverage


def _load_live_outreach_portfolio(repository: CareerRepository) -> dict[str, object]:
    """Load the audited candidate projection only for the real desktop database."""

    if repository.path.name.casefold() != "career_center.sqlite3":
        return {}
    path = (
        Path(__file__).resolve().parents[4]
        / "config"
        / "candidate_outreach_portfolio.json"
    )
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict) or payload.get("schemaVersion") != 1:
        return {}
    if payload.get("profileId") != "primary":
        return {}
    return payload


def _compact_first_outreach_evidence(
    lines: list[str],
    *,
    fallback_projects: str,
) -> str:
    """Choose one behavior-bearing candidate fact without adding a new claim."""

    candidates = [*lines, *fallback_projects.splitlines()]
    for value in candidates:
        text = " ".join(value.strip().lstrip("-*• ").split())
        if not text or any(marker in text for marker in _FIRST_OUTREACH_EDUCATION_MARKERS):
            continue
        if any(
            marker.casefold() in text.casefold()
            for marker in _FIRST_OUTREACH_OBSOLETE_OR_UNVERIFIED_MARKERS
        ):
            continue
        text = text.replace(
            "；这些是合成评测指标，真实外发为0",
            "（合成评测）",
        )
        if len(text) <= 118:
            return text.rstrip("。； ")
        for separator in ("。", "；"):
            boundary = text.find(separator)
            if 48 <= boundary <= 118:
                return text[:boundary].rstrip("。； ")
        return text[:115].rstrip("，；、 ") + "…"
    return ""


def _first_outreach_work_object(terms: list[str]) -> str:
    selected = "、".join(terms[:2]).strip("、 ")
    if not selected:
        return "岗位核心工作对象"
    return selected[:54].rstrip("，；、 ")


def _first_outreach_proof_scope(jd_text: str, terms: list[str]) -> str:
    """Turn role signals into a small proof scope without repeating the JD."""

    normalized = " ".join(
        " ".join((jd_text, *terms)).casefold().split()
    )
    if any(
        marker in normalized
        for marker in ("多模态", "展厅", "语音", "视觉", "屏幕交互")
    ):
        return "一个使用公开素材的多模态交互样例"
    if any(
        marker in normalized
        for marker in ("小程序", "mvp", "全栈", "api对接", "应用开发")
    ):
        return "一个公开或脱敏的最小可运行产品样例"
    if any(marker in normalized for marker in ("跨部门", "工作流", "工作流程", "流程")):
        return "一条公开或脱敏的业务流程"
    if any(marker in normalized for marker in ("客服", "销售", "客户服务")):
        return "一段公开或脱敏的客户服务流程"
    if any(marker in normalized for marker in ("数据分析", "数据处理", "数据集")):
        return "一组公开或脱敏的数据样本"
    work_object = _first_outreach_work_object(terms)
    if work_object == "岗位核心工作对象":
        return "一个公开或脱敏的业务样例"
    return f"公开或脱敏的{work_object}样例"


def _compose_first_outreach_message(
    *,
    profile: object,
    recruiter_evidence: dict[str, object],
    resume_evidence: dict[str, object],
    jd_text: str,
    relevant_skills: list[str],
    proof_scope: str,
    outreach_portfolio: dict[str, object],
) -> str:
    """Build the evidence-breadth structure recovered from the outreach audit."""

    recruiter_projects = _safe_outreach_claims(
        recruiter_evidence,
        evidence_types={"project", "work"},
    )
    resume_projects = _safe_outreach_claims(
        resume_evidence,
        evidence_types={"project", "work"},
    )
    project_claims = recruiter_projects or resume_projects
    project_lines = _rank_confirmed_evidence(
        "\n".join(_claim_display_lines(project_claims)),
        jd_text,
        relevant_skills,
    ).splitlines()
    primary_project = outreach_portfolio.get("primaryAgentProject")
    if isinstance(primary_project, dict) and (
        primary_project.get("status") == "current_reproduced"
    ):
        safe_text = str(primary_project.get("safeOutreachText", "")).strip()
        if safe_text:
            project_lines.insert(0, safe_text)
    evidence_phrase = _compact_first_outreach_evidence(
        project_lines,
        fallback_projects=(
            str(getattr(profile, "projects", "")) if not project_claims else ""
        ),
    )
    if evidence_phrase:
        if len(_claim_titles(project_claims)) >= 2 or (
            outreach_portfolio.get("agentProjectBreadth") == "user_confirmed"
        ):
            project_paragraph = (
                "您好，我做过多款面向不同业务的智能体项目。"
                f"与这类工作更接近的一项是{evidence_phrase}。"
            )
        else:
            project_paragraph = f"您好，我做过{evidence_phrase}。"
    else:
        project_paragraph = "您好，我持续在做可验证的智能体与AI应用项目。"

    hackathon_lines = _hackathon_claim_lines(recruiter_evidence)
    portfolio_hackathon = outreach_portfolio.get("hackathon")
    if isinstance(portfolio_hackathon, dict) and (
        portfolio_hackathon.get("pluralParticipation") == "user_confirmed"
    ):
        safe_text = str(portfolio_hackathon.get("safeOutreachText", "")).strip()
        if safe_text:
            hackathon_lines.insert(0, safe_text)
    breadth_sentences: list[str] = []
    hackathon_phrase = _compact_first_outreach_evidence(
        hackathon_lines,
        fallback_projects="",
    )
    if hackathon_phrase:
        if "多次" in hackathon_phrase and "黑客松" in hackathon_phrase:
            breadth_sentences.append(hackathon_phrase + "。")
        else:
            breadth_sentences.append(
                f"我参加过多次黑客松，其中{hackathon_phrase}。"
            )

    breadth_sentences.append(
        "如果方向合适，希望有机会进一步沟通；我可以展示相关源码、测试、"
        "评测记录和关键设计取舍，说明系统行为与能力边界。"
    )
    return project_paragraph + "\n\n" + "".join(breadth_sentences)


def _validate_first_outreach_message(
    message: str,
    *,
    job_title: str,
    maximum_characters: int = 800,
) -> None:
    """Enforce the reusable first-contact writing boundary before persistence."""

    text = " ".join(message.split())
    if not 60 <= len(text) <= maximum_characters:
        raise ValueError(
            f"首次沟通应保持在60至{maximum_characters}个字符，并只保留可核验内容"
        )
    prohibited = (
        *_FIRST_OUTREACH_EDUCATION_MARKERS,
        "官网",
        "公开来源中的",
        "公开资料提到",
        "结合岗位描述",
        "团队当前最优先",
        "面试安排",
    )
    if any(marker in text for marker in prohibited):
        raise ValueError("首次沟通不能复述企业/JD、教育届别或要求招聘者回答泛化问题")
    if "我们" in text:
        raise ValueError("首次沟通必须使用第一人称我，不能使用我们")
    if any(
        marker in text
        for marker in ("这些经历分别体现", "这些经历体现", "分别体现了")
    ):
        raise ValueError("首次沟通不能使用泛化能力总结，必须保留具体项目行为")
    if any(
        marker.casefold() in text.casefold()
        for marker in _FIRST_OUTREACH_OBSOLETE_OR_UNVERIFIED_MARKERS
    ):
        raise ValueError("首次沟通包含已经失效或尚未核验的历史说法")
    if job_title.strip() and job_title.strip() in text:
        raise ValueError("首次沟通不能重复精确岗位标题")
    if text.endswith(("?", "？")):
        raise ValueError("首次沟通应以可验证交付收束，不向招聘者抛泛化问题")


class ApplicationDraftService:
    def __init__(
        self,
        repository: CareerRepository,
        *,
        outreach_portfolio: dict[str, object] | None = None,
        outreach_package_directory: Path | None = None,
    ) -> None:
        self.repository = repository
        self.outreach_portfolio = (
            dict(outreach_portfolio)
            if outreach_portfolio is not None
            else _load_live_outreach_portfolio(repository)
        )
        self.outreach_package_directory = outreach_package_directory

    def _company_specific_package(
        self,
        opportunity_id: str,
    ) -> dict[str, object] | None:
        return load_current_company_specific_outreach(
            self.repository,
            opportunity_id,
            package_directory=self.outreach_package_directory,
            live_database_only=self.outreach_package_directory is None,
        )

    def _candidate_facts_fingerprint(
        self,
        opportunity_id: str = "",
        *,
        base_fingerprint: str | None = None,
        company_specific_package: object = _PACKAGE_UNSET,
    ) -> str:
        base = base_fingerprint or self.repository.candidate_facts_fingerprint()
        materials = [base]
        if self.outreach_portfolio:
            materials.append(
                json.dumps(
                    self.outreach_portfolio,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
        package = company_specific_package
        if package is _PACKAGE_UNSET:
            package = (
                self._company_specific_package(opportunity_id)
                if opportunity_id.strip()
                else None
            )
        if package is not None:
            materials.append(str(package["fingerprint"]))
        if len(materials) == 1:
            return base
        return sha256("|".join(materials).encode("utf-8")).hexdigest()

    def _approved_resume_revision(
        self,
        opportunity_id: str,
        revision_id: str = "",
    ) -> object | None:
        studio = ResumeStudioService(self.repository)
        explicit = revision_id.strip()
        candidates = []
        if explicit:
            revision = studio.repository.get_revision(explicit)
            if revision is None:
                raise ValueError("指定的简历版本不存在")
            candidates = [revision]
        else:
            document = studio.repository.find_document(
                f"profile:primary:opportunity:{opportunity_id.strip()}:resume"
            )
            if document is None:
                legacy = studio.repository.find_document(
                    f"opportunity:{opportunity_id.strip()}:resume"
                )
                if legacy is not None and legacy.profile_id == "primary":
                    document = legacy
            if document is not None:
                candidates = studio.repository.list_revisions(document.resume_id)
        for revision in candidates:
            document = studio.repository.get_document(revision.resume_id)
            if (
                document is None
                or document.opportunity_id != opportunity_id.strip()
                or document.profile_id != "primary"
            ):
                if explicit:
                    raise ValueError("指定的简历版本不属于当前岗位或当前候选人档案")
                continue
            valid_approval = bool(
                revision.status == "approved"
                and revision.approved_content_hash == revision.content_hash
                and revision.approved_candidate_facts_fingerprint
                == revision.candidate_facts_fingerprint
                and revision.approved_opportunity_source_fingerprint
                == revision.opportunity_source_fingerprint
                and revision.approved_analysis_context_fingerprint
                == revision.analysis_context_fingerprint
                and revision.approved_at
            )
            if valid_approval and not studio.integrity_report(revision).blocking:
                return revision
            if explicit:
                raise ValueError("指定的简历版本尚未批准或已经过期")
        return None

    def _resume_revision_current(self, draft: ApplicationDraft) -> bool:
        if not draft.resume_revision_id:
            return True
        try:
            revision = self._approved_resume_revision(
                draft.opportunity_id,
                draft.resume_revision_id,
            )
        except (RuntimeError, ValueError):
            return False
        return bool(
            revision is not None
            and revision.content_hash == draft.resume_revision_content_hash
        )

    def create(
        self,
        opportunity_id: str,
        *,
        resume_revision_id: str = "",
        advisory_only_constraints: bool = False,
    ) -> dict[str, object]:
        readiness = ApplicationReadinessService(self.repository).evaluate(
            opportunity_id,
            advisory_only_constraints=advisory_only_constraints,
        )
        if not readiness["draftReady"]:
            draft_blockers = [
                str(item.get("detail", "")).strip()
                for item in readiness["checks"]
                if isinstance(item, dict)
                and item.get("status") == "block"
                and item.get("id") in DRAFT_READY_BLOCKING_CHECK_IDS
                and str(item.get("detail", "")).strip()
            ]
            blockers = "；".join(draft_blockers)
            raise ValueError(f"资料尚不足以生成可靠投递草稿：{blockers}")
        opportunity = self.repository.get_opportunity(opportunity_id)
        profile = self.repository.load_profile()
        assessment = self.repository.get_assessment(opportunity_id)
        if opportunity is None or assessment is None:
            raise ValueError("岗位或匹配分析不存在")
        approved_resume = self._approved_resume_revision(
            opportunity_id,
            resume_revision_id,
        )
        evidence_service = CandidateEvidenceService(self.repository)
        resume_evidence = evidence_service.confirmed_snapshot(purpose="resume")
        recruiter_evidence = evidence_service.confirmed_snapshot(
            purpose="recruiter_chat"
        )
        resume_evidence_skills = _claim_skills(resume_evidence)
        # JD/assessment matches may describe what the role needs, not what the
        # candidate has.  Resume and outreach claims therefore come only from
        # confirmed evidence or explicitly saved profile fields.
        relevant_skills = resume_evidence_skills[:5] or profile.skills[:5]
        ordered_skills = list(
            dict.fromkeys([*relevant_skills, *resume_evidence_skills, *profile.skills])
        )
        structured_projects = "\n".join(
            _claim_lines(resume_evidence, evidence_types={"project"})
        )
        structured_publications = "\n".join(
            _claim_lines(resume_evidence, evidence_types={"publication"})
        )
        structured_experience = "\n".join(
            _claim_lines(resume_evidence, evidence_types={"work"})
        )
        structured_certificates = "\n".join(
            _claim_lines(resume_evidence, evidence_types={"certificate"})
        )
        ranked_projects = _rank_confirmed_evidence(
            structured_projects or profile.projects,
            opportunity.jd_text,
            relevant_skills,
        )
        ranked_publications = _rank_confirmed_evidence(
            structured_publications,
            opportunity.jd_text,
            relevant_skills,
        )
        ranked_experience = _rank_confirmed_evidence(
            structured_experience or profile.work_experience,
            opportunity.jd_text,
            relevant_skills,
        )
        match_highlights = "、".join(relevant_skills) or "需结合已确认项目进一步核对"
        resume_markdown = (
            render_resume_markdown(approved_resume.content)
            if approved_resume is not None
            else "\n\n".join(
                (
                    f"# {profile.display_name or '候选人'}",
                    f"目标岗位：{opportunity.job_title}",
                    f"教育背景：{profile.education}｜{profile.major}｜{profile.graduation_year or '毕业时间待补充'}",
                    "## 岗位匹配亮点\n" + match_highlights,
                    "## 核心技能（按JD相关性排序）\n" + "、".join(ordered_skills),
                    "## 与岗位相关的能力摘要\n"
                    + (profile.capability_summary or "能力摘要待用户补充确认"),
                    "## 项目经历（相关证据优先）\n" + (ranked_projects or "尚未填写"),
                    *(
                        ["## 论文与研究\n" + ranked_publications]
                        if ranked_publications
                        else []
                    ),
                    "## 工作/实习经历（相关证据优先）\n"
                    + (ranked_experience or "无已确认记录"),
                    "## 证书与作品\n"
                    + "\n".join(
                        value
                        for value in (
                            structured_certificates or profile.certificates,
                            profile.links,
                        )
                        if value.strip()
                    ),
                )
            ).strip()
        )
        # First contact should show delivered behavior and validation results.
        # Keep publications available as a fallback, but never let a paper title
        # outrank confirmed project or work evidence merely through keyword overlap.
        ranked_recruiter_claims: list[str] = []
        ranked_publication_claims: list[str] = []
        for evidence_types in ({"project"}, {"work"}, {"publication"}):
            claim_lines = _claim_lines(
                recruiter_evidence,
                evidence_types=evidence_types,
            )
            ranked_lines = _rank_confirmed_evidence(
                "\n".join(claim_lines),
                opportunity.jd_text,
                relevant_skills,
            ).splitlines()
            if evidence_types == {"publication"}:
                ranked_publication_claims.extend(ranked_lines)
            else:
                ranked_recruiter_claims.extend(ranked_lines)
        # Resume-scoped project evidence may be stricter than recruiter-chat
        # evidence. It remains a verbatim fallback and stays ahead of papers.
        ranked_recruiter_claims.extend(ranked_projects.splitlines())
        ranked_recruiter_claims.extend(ranked_publication_claims)
        evidence_phrase = _compact_first_outreach_evidence(
            ranked_recruiter_claims,
            fallback_projects="",
        )
        proof_scope = _first_outreach_proof_scope(
            opportunity.jd_text,
            _job_focus_terms(self.repository, opportunity_id),
        )
        if evidence_phrase:
            message = (
                f"您好，我做过{evidence_phrase}。"
                "如果方向合适，希望有机会进一步沟通；我可以展示相关源码、测试、"
                "评测记录和关键设计取舍，说明系统行为与能力边界。"
            )
        else:
            message = (
                "您好，我希望进一步沟通这个岗位。"
                "我可以展示相关源码、测试、评测记录和关键设计取舍，"
                "说明系统行为与能力边界。"
            )
        message = _compose_first_outreach_message(
            profile=profile,
            recruiter_evidence=recruiter_evidence,
            resume_evidence=resume_evidence,
            jd_text=opportunity.jd_text,
            relevant_skills=relevant_skills,
            proof_scope=proof_scope,
            outreach_portfolio=self.outreach_portfolio,
        )
        maximum_outreach_characters = 800
        company_package = self._company_specific_package(opportunity_id)
        if company_package is not None:
            message = str(company_package["message"])
            package_payload = company_package.get("payload", {})
            package_style = (
                package_payload.get("messageStyle", {})
                if isinstance(package_payload, dict)
                else {}
            )
            if (
                isinstance(package_style, dict)
                and package_style.get("portfolioStyleExplicitlyRequested") is True
                and package_style.get("specificProofProject") is True
            ):
                maximum_outreach_characters = 950
        _validate_first_outreach_message(
            message,
            job_title=opportunity.job_title,
            maximum_characters=maximum_outreach_characters,
        )
        draft = ApplicationDraft(
            draft_id=f"application_{uuid4().hex}",
            opportunity_id=opportunity_id,
            resume_markdown=resume_markdown,
            message_draft=message,
            content_hash=application_draft_content_hash(resume_markdown, message),
            source_fingerprint=opportunity_source_fingerprint(opportunity),
            profile_fingerprint=self._candidate_facts_fingerprint(opportunity_id),
            analysis_context_fingerprint=(
                self.repository.analysis_context_fingerprint(opportunity_id)
            ),
            resume_revision_id=(
                approved_resume.revision_id if approved_resume is not None else ""
            ),
            resume_revision_content_hash=(
                approved_resume.content_hash if approved_resume is not None else ""
            ),
        )
        latest = self.repository.list_application_drafts(
            opportunity_id,
            limit=1,
        )
        if latest:
            existing = latest[0]
            if (
                existing.status == "draft"
                and existing.content_hash == draft.content_hash
                and existing.source_fingerprint == draft.source_fingerprint
                and existing.profile_fingerprint == draft.profile_fingerprint
                and existing.analysis_context_fingerprint
                == draft.analysis_context_fingerprint
                and existing.resume_revision_id == draft.resume_revision_id
                and existing.resume_revision_content_hash
                == draft.resume_revision_content_hash
            ):
                return self._payload(existing)
        self.repository.save_application_draft(draft)
        return self._payload(draft)

    def approve(
        self,
        draft_id: str,
        *,
        confirmation: str,
        note: str = "",
    ) -> dict[str, object]:
        if confirmation.strip() != APPROVAL_CONFIRMATION:
            raise ValueError(f"批准草稿必须明确输入：{APPROVAL_CONFIRMATION}")
        draft = self.repository.get_application_draft(draft_id)
        if draft is None:
            raise ValueError("投递草稿不存在")
        if draft.status == "cancelled":
            raise ValueError("已取消的投递草稿不能批准")
        opportunity = self.repository.get_opportunity(draft.opportunity_id)
        if opportunity is None:
            raise ValueError("投递草稿关联的岗位不存在")
        current_content_hash = application_draft_content_hash(
            draft.resume_markdown,
            draft.message_draft,
        )
        current_source_fingerprint = opportunity_source_fingerprint(opportunity)
        current_profile_fingerprint = self._candidate_facts_fingerprint(
            draft.opportunity_id
        )
        current_analysis_context_fingerprint = (
            self.repository.analysis_context_fingerprint(draft.opportunity_id)
        )
        if draft.content_hash != current_content_hash:
            raise ValueError("草稿内容已变化，请重新生成后再批准")
        if draft.source_fingerprint != current_source_fingerprint:
            raise ValueError("岗位JD或目标信息已变化，请重新生成草稿后再批准")
        if draft.profile_fingerprint != current_profile_fingerprint:
            raise ValueError("候选人画像或已确认能力证据已变化，请重新生成草稿后再批准")
        if (
            draft.analysis_context_fingerprint
            != current_analysis_context_fingerprint
        ):
            raise ValueError(
                "需求、研究证据、岗位分析或评分设置已变化，"
                "请重新生成草稿后再批准"
            )
        if not self._resume_revision_current(draft):
            raise ValueError("绑定的岗位简历版本未批准、已变化或已经过期，请重新选择")
        approved_at = _utc_now()
        approved = replace(
            draft,
            status="approved",
            approval_note=note.strip(),
            approved_content_hash=current_content_hash,
            approved_source_fingerprint=current_source_fingerprint,
            approved_profile_fingerprint=current_profile_fingerprint,
            approved_analysis_context_fingerprint=(
                current_analysis_context_fingerprint
            ),
            approved_resume_revision_id=draft.resume_revision_id,
            approved_resume_revision_content_hash=(
                draft.resume_revision_content_hash
            ),
            approved_at=approved_at,
            version=draft.version + 1,
            updated_at=approved_at,
        )
        self.repository.save_application_draft(
            approved,
            expected_version=draft.version,
        )
        return self._payload(approved)

    def get(self, draft_id: str) -> dict[str, object]:
        draft = self.repository.get_application_draft(draft_id)
        if draft is None:
            raise ValueError("投递草稿不存在")
        return self._payload(draft)

    def list(
        self,
        opportunity_id: str = "",
        *,
        limit: int = 0,
    ) -> list[dict[str, object]]:
        items = self.repository.list_application_drafts(
            opportunity_id,
            limit=limit,
        )
        if not items:
            return []
        base_fingerprint = self.repository.candidate_facts_fingerprint()
        packages = load_current_company_specific_outreach_batch(
            self.repository,
            {item.opportunity_id for item in items},
            package_directory=self.outreach_package_directory,
            live_database_only=self.outreach_package_directory is None,
        )
        return [
            self._payload(
                item,
                base_fingerprint=base_fingerprint,
                company_specific_package=packages.get(item.opportunity_id),
            )
            for item in items
        ]

    def _payload(
        self,
        draft: ApplicationDraft,
        *,
        base_fingerprint: str | None = None,
        company_specific_package: object = _PACKAGE_UNSET,
    ) -> dict[str, object]:
        opportunity = self.repository.get_opportunity(draft.opportunity_id)
        current_content_hash = application_draft_content_hash(
            draft.resume_markdown,
            draft.message_draft,
        )
        current_source_fingerprint = (
            opportunity_source_fingerprint(opportunity) if opportunity else ""
        )
        current_profile_fingerprint = self._candidate_facts_fingerprint(
            draft.opportunity_id,
            base_fingerprint=base_fingerprint,
            company_specific_package=company_specific_package,
        )
        current_analysis_context_fingerprint = (
            self.repository.analysis_context_fingerprint(draft.opportunity_id)
            if opportunity
            else ""
        )
        content_current = draft.content_hash == current_content_hash
        source_current = draft.source_fingerprint == current_source_fingerprint
        profile_current = draft.profile_fingerprint == current_profile_fingerprint
        analysis_context_current = (
            draft.analysis_context_fingerprint
            == current_analysis_context_fingerprint
        )
        resume_revision_current = self._resume_revision_current(draft)
        approval_current = bool(
            draft.status == "approved"
            and content_current
            and source_current
            and profile_current
            and analysis_context_current
            and resume_revision_current
            and draft.approved_content_hash == current_content_hash
            and draft.approved_source_fingerprint == current_source_fingerprint
            and draft.approved_profile_fingerprint == current_profile_fingerprint
            and draft.approved_analysis_context_fingerprint
            == current_analysis_context_fingerprint
            and (
                not draft.resume_revision_id
                or (
                    draft.approved_resume_revision_id == draft.resume_revision_id
                    and draft.approved_resume_revision_content_hash
                    == draft.resume_revision_content_hash
                )
            )
            and draft.approved_at
        )
        return {
            **asdict(draft),
            "contentCurrent": content_current,
            "sourceCurrent": source_current,
            "profileCurrent": profile_current,
            "analysisContextCurrent": analysis_context_current,
            "resumeRevisionCurrent": resume_revision_current,
            "approvalCurrent": approval_current,
            "liveExecutionEnabled": False,
            "nextStep": (
                "候选人事实、岗位或草稿内容已变化，请重新生成后再审核"
                if not (
                    content_current
                    and source_current
                    and profile_current
                    and analysis_context_current
                )
                else (
                    "等待用户逐岗位确认"
                    if draft.status == "draft"
                    else (
                        "仅允许进入模拟提交，真实执行仍关闭"
                        if approval_current
                        else "批准已失效，请重新批准当前版本"
                    )
                )
            ),
        }
