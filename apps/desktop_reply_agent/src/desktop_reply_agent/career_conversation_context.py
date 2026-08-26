from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .candidate_evidence import CandidateEvidenceService
from .career_models import (
    ApplicationStatus,
    opportunity_source_fingerprint,
)
from .career_store import CareerRepository
from .assessment_freshness import assessment_freshness


STATUS_LABELS = {
    ApplicationStatus.DISCOVERED: "待调研",
    ApplicationStatus.RESEARCHING: "调研中",
    ApplicationStatus.READY: "准备投递",
    ApplicationStatus.APPLIED: "已投递",
    ApplicationStatus.HR_CHAT: "HR沟通中",
    ApplicationStatus.WRITTEN_TEST: "笔试中",
    ApplicationStatus.INTERVIEW: "面试中",
    ApplicationStatus.OFFER: "已获Offer",
    ApplicationStatus.REJECTED: "未通过",
    ApplicationStatus.ARCHIVED: "已归档",
}


def _clip(value: object, maximum_characters: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= maximum_characters:
        return text
    return text[: max(0, maximum_characters - 1)].rstrip() + "…"


def _joined(values: Iterable[object], fallback: str = "未记录") -> str:
    result = "、".join(str(value).strip() for value in values if str(value).strip())
    return result or fallback


@dataclass(frozen=True, slots=True)
class CareerConversationContext:
    """One bounded, opportunity-scoped snapshot for a recruitment conversation."""

    opportunity_id: str
    rules: tuple[str, ...]


class CareerConversationContextBuilder:
    """Build the latest HR context at generation time, never at contact-bind time."""

    def __init__(self, repository: CareerRepository) -> None:
        self.repository = repository

    def build(self, opportunity_id: str) -> CareerConversationContext:
        normalized_id = opportunity_id.strip()
        opportunity = self.repository.get_opportunity(normalized_id)
        if opportunity is None:
            raise ValueError(f"绑定岗位不存在：{normalized_id or '空标识'}")

        profile = self.repository.load_profile()
        assessment = self.repository.get_assessment(normalized_id)
        requirements = self.repository.list_job_requirements(normalized_id)
        drafts = self.repository.list_application_drafts(normalized_id)
        evidence = self._evidence(normalized_id)
        candidate_evidence_service = CandidateEvidenceService(self.repository)
        recruiter_candidate_evidence = candidate_evidence_service.confirmed_snapshot(
            purpose="recruiter_chat"
        )
        freshness = assessment_freshness(self.repository, normalized_id)

        rules: list[str] = [
            "招聘场景只生成草稿：禁止真实外发，也禁止代用户作出承诺。",
            "[招聘安全边界] 当前只能生成候选回复或主动沟通草稿；真实外发、投递、接受Offer和签署承诺均处于关闭状态。",
            "只可使用本岗位绑定上下文及用户已经确认的个人信息；不得读取、混用或暗示其他岗位、其他公司、其他HR的内容。",
            "不得虚构学历、项目、工作年限、技能熟练度、薪资、入职时间或工作地点；未知内容应明确询问HR或等待用户确认。",
            "薪资、地点、入职时间、合同、背调、Offer决定及任何不可逆承诺必须停留在草稿并等待用户明确确认。",
            (
                f"[岗位绑定] 仅限 opportunity_id={opportunity.opportunity_id}；"
                f"{opportunity.company_name}｜{opportunity.job_title}｜"
                f"{opportunity.city or '城市未记录'}｜{opportunity.salary_text or '薪资未记录'}｜"
                f"阶段：{STATUS_LABELS.get(opportunity.status, opportunity.status.value)}。"
            ),
        ]
        profile_rules = self._profile_rules(profile)
        rules.extend(profile_rules[:3])
        rules.extend(self._candidate_evidence_rules(recruiter_candidate_evidence))
        rules.extend(self._opportunity_rules(opportunity))
        rules.extend(
            self._assessment_rules(
                assessment,
                assessment_current=bool(freshness["current"]),
                freshness_method=str(freshness["method"]),
            )
        )
        rules.extend(self._draft_rules(opportunity, drafts))
        rules.extend(self._evidence_rules(evidence))
        rules.extend(self._requirement_rules(requirements))
        rules.extend(profile_rules[3:])
        return CareerConversationContext(normalized_id, tuple(rules))

    def _evidence(self, opportunity_id: str) -> list[object]:
        reader = getattr(self.repository, "list_research_evidence_context", None)
        if callable(reader):
            return list(reader(opportunity_id))
        return list(self.repository.list_research_evidence(opportunity_id))

    @staticmethod
    def _profile_rules(profile: object) -> list[str]:
        salary_min = int(
            getattr(profile, "salary_target_min_k", 0)
            or getattr(profile, "salary_min_k", 0)
            or 0
        )
        salary_max = int(
            getattr(profile, "salary_target_max_k", 0)
            or getattr(profile, "salary_max_k", 0)
            or 0
        )
        salary = (
            f"{salary_min or '?'}-{salary_max or '?'}K/月"
            if salary_min or salary_max
            else "未确认"
        )
        values = [
            (
                "[用户确认画像] "
                f"学历：{_clip(getattr(profile, 'education', ''), 160) or '未记录'}；"
                f"专业：{_clip(getattr(profile, 'major', ''), 80) or '未记录'}；"
                f"毕业年份：{_clip(getattr(profile, 'graduation_year', ''), 40) or '未记录'}。"
            ),
            (
                "[用户确认偏好] "
                f"目标方向：{_joined(getattr(profile, 'target_roles', ()))}；"
                f"城市：{_joined(getattr(profile, 'preferred_cities', ()))}；"
                f"对外核心薪资目标：{salary}；"
                "具体薪资仍需本人确认后回复。"
            ),
            (
                "[用户确认场景偏好] "
                + _joined(getattr(profile, "preferred_work_scenarios", ()))
            ),
            "[用户确认技能] " + _clip(_joined(getattr(profile, "skills", ())), 600),
        ]
        for label, field_name, limit in (
            ("能力摘要", "capability_summary", 700),
            ("项目经历", "projects", 900),
            ("工作经历", "work_experience", 700),
            ("个人约束", "personal_constraints", 400),
        ):
            value = _clip(getattr(profile, field_name, ""), limit)
            if value:
                values.append(f"[用户确认{label}] {value}")
        return values

    @staticmethod
    def _opportunity_rules(opportunity: object) -> list[str]:
        rules: list[str] = []
        for label, field_name, limit in (
            ("JD原文", "jd_text", 700),
            ("实际工作内容", "role_responsibilities", 500),
            ("工作时长", "work_schedule", 300),
            ("面试形式", "interview_format", 300),
            ("笔试信息", "written_test", 300),
            ("面试难度", "interview_difficulty", 300),
            ("面试重点", "interview_topics", 500),
        ):
            value = _clip(getattr(opportunity, field_name, ""), limit)
            if value:
                rules.append(f"[当前岗位{label}] {value}")
        return rules

    @staticmethod
    def _assessment_rules(
        assessment: object | None,
        *,
        assessment_current: bool,
        freshness_method: str,
    ) -> list[str]:
        if assessment is None:
            return ["[岗位分析状态] 尚无分析结论，不得自行推断匹配度或招聘难度。"]
        stale_notice = ""
        if not assessment_current:
            stale_notice = (
                "；该分析未绑定当前候选人、岗位、要求、研究证据或评分策略，属于待刷新参考，"
                "不得覆盖最新事实"
            )
        elif freshness_method == "legacy_timestamp_fallback":
            stale_notice = "；该分析来自旧版时间戳校验，建议重新分析以升级为语义指纹绑定"
        rules = [
            (
                "[岗位分析结论，非已确认事实] "
                f"总分{getattr(assessment, 'total_score', 0)}/100；"
                f"建议：{_clip(getattr(assessment, 'recommendation', ''), 240) or '未记录'}"
                f"{stale_notice}。"
            ),
            "[可直接举证技能] "
            + _clip(_joined(getattr(assessment, "matched_skills", ())), 500),
            "[短期可补但不得宣称已掌握] "
            + _clip(_joined(getattr(assessment, "quick_learn_gaps", ())), 500),
            "[不可擅自承诺的缺口] "
            + _clip(_joined(getattr(assessment, "blocking_gaps", ()), "暂无已识别项"), 500),
        ]
        questions = getattr(assessment, "hr_questions", ())
        if questions:
            rules.append("[建议向HR确认] " + _clip(_joined(questions), 700))
        return rules

    def _draft_rules(
        self,
        opportunity: object,
        drafts: list[object],
    ) -> list[str]:
        if not drafts:
            return ["[投递草稿状态] 尚未生成岗位专属草稿；不得声称已经投递。"]
        draft = drafts[0]
        expected_source = opportunity_source_fingerprint(opportunity)  # type: ignore[arg-type]
        expected_profile = self.repository.candidate_facts_fingerprint()
        expected_analysis_context = self.repository.analysis_context_fingerprint(
            str(getattr(opportunity, "opportunity_id", ""))
        )
        status = str(getattr(draft, "status", "draft"))
        current_content_hash = str(getattr(draft, "content_hash", ""))
        approval_valid = (
            status == "approved"
            and bool(current_content_hash)
            and getattr(draft, "approved_content_hash", "") == current_content_hash
            and getattr(draft, "source_fingerprint", "") == expected_source
            and getattr(draft, "approved_source_fingerprint", "") == expected_source
            and getattr(draft, "profile_fingerprint", "") == expected_profile
            and getattr(draft, "approved_profile_fingerprint", "")
            == expected_profile
            and getattr(draft, "analysis_context_fingerprint", "")
            == expected_analysis_context
            and getattr(draft, "approved_analysis_context_fingerprint", "")
            == expected_analysis_context
            and bool(str(getattr(draft, "approved_at", "")).strip())
        )
        return [
            (
                "[投递草稿状态] "
                f"版本{getattr(draft, 'version', 1)}；状态={status}；"
                f"内容与当前JD绑定批准={'有效' if approval_valid else '无效或未批准'}；"
                "即使批准有效，真实外发仍关闭。"
            )
        ]

    @staticmethod
    def _candidate_evidence_rules(snapshot: dict[str, object]) -> list[str]:
        raw_claims = snapshot.get("claims", [])
        if not isinstance(raw_claims, list):
            return []
        rules: list[str] = []
        for raw_claim in raw_claims[:16]:
            if not isinstance(raw_claim, dict):
                continue
            statement = _clip(raw_claim.get("statement", ""), 500)
            if not statement:
                continue
            title = _clip(raw_claim.get("title", ""), 120)
            rules.append(
                "[用户确认且允许HR沟通使用的能力证据] "
                + (f"{title}：" if title else "")
                + statement
            )
        return rules

    @staticmethod
    def _requirement_rules(requirements: list[object]) -> list[str]:
        if not requirements:
            return []
        ordered = sorted(
            requirements,
            key=lambda item: (
                0 if getattr(item, "importance", "unknown") == "required" else 1,
                str(getattr(item, "category", "")),
                str(getattr(item, "canonical_name", "")),
            ),
        )
        result: list[str] = []
        for item in ordered[:16]:
            result.append(
                "[结构化岗位要求] "
                f"{getattr(item, 'importance', 'unknown')}/"
                f"{getattr(item, 'category', 'other')}｜"
                f"{_clip(getattr(item, 'canonical_name', ''), 100)}｜"
                f"{_clip(getattr(item, 'requirement_text', ''), 260)}"
            )
        return result

    @staticmethod
    def _evidence_rules(evidence: list[object]) -> list[str]:
        superseded_ids = {
            str(getattr(item, "supersedes_evidence_id", "")).strip()
            for item in evidence
            if str(getattr(item, "supersedes_evidence_id", "")).strip()
        }
        current = [
            item
            for item in evidence
            if str(getattr(item, "evidence_id", "")).strip() not in superseded_ids
        ]
        ordered = sorted(
            current,
            key=lambda item: str(getattr(item, "captured_at", "")),
            reverse=True,
        )
        ordered.sort(
            key=lambda item: int(getattr(item, "confidence", 0) or 0),
            reverse=True,
        )
        result: list[str] = []
        for index, item in enumerate(ordered[:12], start=1):
            citation = str(getattr(item, "citation_key", "")).strip() or f"E-{index:03d}"
            claim_type = str(getattr(item, "claim_type", "reported_claim"))
            result.append(
                "[公司/岗位研究证据，按来源可信度使用] "
                f"{citation}｜{getattr(item, 'category', 'unknown')}｜"
                f"{claim_type}｜可信度{int(getattr(item, 'confidence', 0) or 0)}｜"
                f"{_clip(getattr(item, 'summary', ''), 360)}｜"
                f"来源：{_clip(getattr(item, 'source_title', ''), 120)} "
                f"{_clip(getattr(item, 'source_url', ''), 240)}"
            )
        if not result:
            result.append("[研究证据状态] 尚无可引用的公司/岗位证据；不得把网络印象写成事实。")
        return result
