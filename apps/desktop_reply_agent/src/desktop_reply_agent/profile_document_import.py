from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from pypdf import PdfReader

from .career_analysis import COMMON_SKILLS
from .career_models import CandidateProfile


MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_EXTRACTED_CHARACTERS = 120_000
SUPPORTED_SUFFIXES = {".txt", ".md", ".json", ".docx", ".pdf"}
PREFERENCE_UPDATE_FLAG = "candidate_preference_update"
PREFERENCE_UPDATE_FIELDS = {
    "target_roles",
    "preferred_cities",
    "preferred_industries",
    "preferred_work_scenarios",
    "excluded_industries",
    "preferred_company_stages",
    "preferred_employment_types",
    "preferred_work_modes",
    "acceptable_work_schedules",
    "salary_min_k",
    "salary_max_k",
    "salary_target_min_k",
    "salary_target_max_k",
    "career_goal",
    "personal_constraints",
}


@dataclass(frozen=True, slots=True)
class ProfileDocumentDraft:
    source_path: str
    profile: CandidateProfile
    detected_fields: tuple[str, ...]
    extracted_characters: int
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sourcePath": self.source_path,
            "profile": self.profile.to_dict(),
            "detectedFields": list(self.detected_fields),
            "extractedCharacters": self.extracted_characters,
            "warnings": list(self.warnings),
            "saved": False,
        }


def _validate_path(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise ValueError("职业资料文件不存在")
    if resolved.suffix.casefold() not in SUPPORTED_SUFFIXES:
        raise ValueError("仅支持TXT、Markdown、JSON、Word DOCX和PDF文件")
    if resolved.stat().st_size > MAX_DOCUMENT_BYTES:
        raise ValueError("职业资料文件不能超过20MB")
    return resolved


def _docx_text(path: Path) -> str:
    try:
        with ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (BadZipFile, KeyError) as exc:
        raise ValueError("Word文件结构无效或已损坏") from exc
    root = ElementTree.fromstring(xml)
    paragraphs: list[str] = []
    for paragraph in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
        text = "".join(
            node.text or ""
            for node in paragraph.iter(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
            )
        ).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _pdf_text(path: Path) -> str:
    try:
        reader = PdfReader(str(path))
        return "\n".join((page.extract_text() or "").strip() for page in reader.pages)
    except Exception as exc:
        raise ValueError("PDF文字解析失败；扫描版PDF需要先进行OCR") from exc


def extract_profile_document(path: Path) -> tuple[str, dict[str, Any] | None]:
    resolved = _validate_path(path)
    suffix = resolved.suffix.casefold()
    structured: dict[str, Any] | None = None
    if suffix == ".docx":
        text = _docx_text(resolved)
    elif suffix == ".pdf":
        text = _pdf_text(resolved)
    else:
        text = resolved.read_text(encoding="utf-8-sig")
        if suffix == ".json":
            try:
                payload = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError("JSON职业资料格式无效") from exc
            if not isinstance(payload, dict):
                raise ValueError("JSON职业资料根节点必须是对象")
            structured = payload.get("profile", payload)
            if not isinstance(structured, dict):
                raise ValueError("JSON中的profile必须是对象")
    normalized = text.replace("\x00", "").strip()[:MAX_EXTRACTED_CHARACTERS]
    if not normalized and structured is None:
        raise ValueError("没有从文件中提取到文字；扫描版PDF请先进行OCR")
    return normalized, structured


def _labeled_value(text: str, labels: tuple[str, ...]) -> str:
    label_pattern = "|".join(re.escape(label) for label in labels)
    match = re.search(
        rf"(?im)^\s*(?:{label_pattern})\s*[:：]\s*([^\n]{{1,120}})$",
        text,
    )
    return match.group(1).strip() if match else ""


def _split_values(value: str) -> list[str]:
    return list(
        dict.fromkeys(
            item.strip()
            for item in re.split(r"[,，、;/；|]", value)
            if item.strip()
        )
    )


def _section(text: str, headings: tuple[str, ...]) -> str:
    heading_pattern = "|".join(re.escape(item) for item in headings)
    match = re.search(
        rf"(?ims)^\s*(?:{heading_pattern})\s*[:：]?\s*$\n(.*?)(?=^\s*[\u4e00-\u9fffA-Za-z]{{2,20}}\s*[:：]?\s*$\n|\Z)",
        text,
    )
    return match.group(1).strip() if match else ""


def _merge(existing: str, detected: str) -> str:
    return existing.strip() or detected.strip()


def _merge_list(existing: list[str], detected: list[str]) -> list[str]:
    return existing or detected


def _merge_int(existing: int, detected: Any) -> int:
    if existing:
        return existing
    if detected in ("", None):
        return 0
    try:
        return int(detected)
    except (TypeError, ValueError):
        return 0


def _salary_k_value(value: str) -> int:
    match = re.search(r"\d+", value.replace(",", ""))
    return int(match.group(0)) if match else 0


def build_profile_document_draft(
    path: Path,
    base_profile: CandidateProfile | None = None,
) -> ProfileDocumentDraft:
    resolved = _validate_path(path)
    text, structured = extract_profile_document(resolved)
    base = base_profile or CandidateProfile()
    detected: dict[str, Any] = {}
    warnings: list[str] = []
    replace_preferences = False
    if structured is not None:
        replace_preferences = structured.get(PREFERENCE_UPDATE_FLAG) is True
        allowed = {
            name: structured[name]
            for name in CandidateProfile.__dataclass_fields__
            if name in structured and name not in {"profile_id", "updated_at"}
        }
        parsed = CandidateProfile.from_dict({"profile_id": "primary", **allowed})
        for name in allowed:
            detected[name] = getattr(parsed, name)
    else:
        education = _labeled_value(text, ("学历", "最高学历"))
        if not education:
            education = next(
                (value for value in ("博士", "硕士", "本科", "大专") if value in text),
                "",
            )
        detected.update(
            {
                "display_name": _labeled_value(text, ("姓名", "称呼")),
                "education": education,
                "major": _labeled_value(text, ("专业", "所学专业")),
                "graduation_year": _labeled_value(text, ("毕业年份", "毕业时间")),
                "target_roles": _split_values(
                    _labeled_value(text, ("目标岗位", "求职方向", "目标方向"))
                ),
                "preferred_cities": _split_values(
                    _labeled_value(text, ("目标城市", "期望城市", "工作地点"))
                ),
                "preferred_industries": _split_values(
                    _labeled_value(text, ("目标行业", "期望行业", "偏好行业"))
                ),
                "preferred_work_scenarios": _split_values(
                    _labeled_value(
                        text,
                        ("优先工作场景", "偏好工作场景", "目标工作场景"),
                    )
                ),
                "excluded_industries": _split_values(
                    _labeled_value(text, ("排除行业", "不考虑行业"))
                ),
                "preferred_company_stages": _split_values(
                    _labeled_value(text, ("公司阶段", "企业阶段", "偏好公司阶段"))
                ),
                "preferred_employment_types": _split_values(
                    _labeled_value(text, ("求职类型", "用工类型", "工作类型"))
                ),
                "preferred_work_modes": _split_values(
                    _labeled_value(text, ("工作模式", "办公模式", "工作方式"))
                ),
                "acceptable_work_schedules": _split_values(
                    _labeled_value(
                        text,
                        ("可接受作息", "作息偏好", "可接受工作时长", "工作时长偏好"),
                    )
                ),
                "salary_min_k": _salary_k_value(
                    _labeled_value(
                        text,
                        ("最低期望薪资", "最低薪资", "最低期望薪资K/月"),
                    )
                ),
                "salary_max_k": _salary_k_value(
                    _labeled_value(
                        text,
                        ("最高期望薪资", "最高薪资", "最高期望薪资K/月"),
                    )
                ),
                "salary_target_min_k": _salary_k_value(
                    _labeled_value(
                        text,
                        ("核心目标薪资下限", "核心薪资下限", "目标薪资下限"),
                    )
                ),
                "salary_target_max_k": _salary_k_value(
                    _labeled_value(
                        text,
                        ("核心目标薪资上限", "核心薪资上限", "目标薪资上限"),
                    )
                ),
                "skills": [
                    skill
                    for skill in COMMON_SKILLS
                    if re.search(re.escape(skill), text, flags=re.IGNORECASE)
                ],
                "projects": _section(text, ("项目经历", "项目经验")),
                "work_experience": _section(text, ("工作经历", "实习经历", "工作/实习经历")),
                "certificates": _section(text, ("证书", "获奖经历", "荣誉证书")),
                "career_goal": _labeled_value(text, ("职业目标", "求职目标")),
                "personal_constraints": _labeled_value(
                    text,
                    ("个人限制", "个人限制/偏好", "其他限制"),
                )
                or _section(text, ("个人限制", "个人限制/偏好", "其他限制")),
            }
        )
        links = re.findall(r"https?://[^\s，,；;]+", text)
        detected["links"] = "\n".join(dict.fromkeys(links))
        if not detected["projects"] and not detected["work_experience"]:
            warnings.append("未识别到明确的项目或工作经历分节，请在保存前人工补充")

    if replace_preferences:
        warnings.append(
            "这是候选人偏好更新草稿；只替换白名单偏好字段，仍需本人检查后手动保存。"
        )

    def preference_list(field_name: str, existing: list[str]) -> list[str]:
        detected_values = list(detected.get(field_name, []))
        if (
            replace_preferences
            and field_name in PREFERENCE_UPDATE_FIELDS
            and field_name in detected
        ):
            return detected_values
        return _merge_list(existing, detected_values)

    def preference_int(field_name: str, existing: int) -> int:
        if (
            replace_preferences
            and field_name in PREFERENCE_UPDATE_FIELDS
            and field_name in detected
        ):
            return int(detected.get(field_name, 0) or 0)
        return _merge_int(existing, detected.get(field_name))

    def preference_text(field_name: str, existing: str) -> str:
        detected_value = str(detected.get(field_name, ""))
        if (
            replace_preferences
            and field_name in PREFERENCE_UPDATE_FIELDS
            and field_name in detected
        ):
            return detected_value.strip()
        return _merge(existing, detected_value)

    detected_fields = tuple(
        name for name, value in detected.items() if value not in ("", [], None)
    )
    profile = CandidateProfile(
        profile_id="primary",
        display_name=_merge(base.display_name, str(detected.get("display_name", ""))),
        education=_merge(base.education, str(detected.get("education", ""))),
        major=_merge(base.major, str(detected.get("major", ""))),
        graduation_year=_merge(
            base.graduation_year,
            str(detected.get("graduation_year", "")),
        ),
        target_roles=preference_list("target_roles", base.target_roles),
        preferred_cities=preference_list(
            "preferred_cities",
            base.preferred_cities,
        ),
        preferred_industries=preference_list(
            "preferred_industries",
            base.preferred_industries,
        ),
        preferred_work_scenarios=preference_list(
            "preferred_work_scenarios",
            base.preferred_work_scenarios,
        ),
        excluded_industries=preference_list(
            "excluded_industries",
            base.excluded_industries,
        ),
        preferred_company_stages=preference_list(
            "preferred_company_stages",
            base.preferred_company_stages,
        ),
        preferred_employment_types=preference_list(
            "preferred_employment_types",
            (
                base.preferred_employment_types
                if base_profile is not None
                else []
            ),
        )
        or base.preferred_employment_types,
        preferred_work_modes=preference_list(
            "preferred_work_modes",
            base.preferred_work_modes,
        ),
        acceptable_work_schedules=preference_list(
            "acceptable_work_schedules",
            base.acceptable_work_schedules,
        ),
        salary_min_k=preference_int("salary_min_k", base.salary_min_k),
        salary_max_k=preference_int("salary_max_k", base.salary_max_k),
        salary_target_min_k=preference_int(
            "salary_target_min_k",
            base.salary_target_min_k,
        ),
        salary_target_max_k=preference_int(
            "salary_target_max_k",
            base.salary_target_max_k,
        ),
        skills=_merge_list(base.skills, list(detected.get("skills", []))),
        projects=_merge(base.projects, str(detected.get("projects", ""))),
        work_experience=_merge(
            base.work_experience,
            str(detected.get("work_experience", "")),
        ),
        certificates=_merge(base.certificates, str(detected.get("certificates", ""))),
        links=_merge(base.links, str(detected.get("links", ""))),
        career_goal=preference_text("career_goal", base.career_goal),
        personal_constraints=preference_text(
            "personal_constraints",
            base.personal_constraints,
        ),
        capability_summary=_merge(
            base.capability_summary,
            str(detected.get("capability_summary", "")),
        ),
    )
    profile.validate()
    return ProfileDocumentDraft(
        source_path=str(resolved),
        profile=profile,
        detected_fields=detected_fields,
        extracted_characters=len(text),
        warnings=tuple(warnings),
    )
