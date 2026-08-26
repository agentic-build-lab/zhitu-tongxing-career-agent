from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable
from uuid import uuid4

from .career_models import CANDIDATE_PREFERENCE_FIELDS, CandidateProfile
from .career_store import CareerRepository
from .profile_document_import import (
    MAX_DOCUMENT_BYTES,
    SUPPORTED_SUFFIXES,
    build_profile_document_draft,
)


APPLICATION_PROFILE_CONTRACT = "candidate_application_profile_v1"
APPLICATION_PROFILE_EXPORT_FORMAT = "CandidateLocalApplicationProfile"
OPENJOB_AUTOFILL_EXPORT_FORMAT = "OpenJobAutofillProfileBackup"
MAX_APPLICATION_FIELDS = 500
MAX_FIELD_VALUE_CHARACTERS = 12_000


SECTION_LABELS = {
    "basic": "基本信息",
    "intention": "求职意向",
    "education": "教育经历",
    "internship": "实习经历",
    "work": "工作经历",
    "project": "项目经历",
    "student": "校园经历",
    "awards": "奖项荣誉",
    "language": "语言能力",
    "computer": "专业技能",
    "certificates": "证书资质",
    "family": "家庭情况",
    "self": "自我描述",
    "declarations": "声明类问题",
    "links": "个人链接",
    "other": "其他信息",
}

SECTION_ORDER = tuple(SECTION_LABELS)

# OpenJobAutofill 1.0.2 (MIT, pinned by this workspace) treats these sections
# as repeatable records.  The remaining known sections are simple value maps;
# workspace-only sections such as ``links`` are exported as custom sections.
OPENJOB_AUTOFILL_REPEAT_SECTIONS = frozenset(
    {
        "intention",
        "education",
        "internship",
        "work",
        "performance",
        "project",
        "student",
        "awards",
        "language",
        "computer",
        "certificates",
        "training",
        "papers",
        "patents",
        "family",
    }
)
OPENJOB_AUTOFILL_SIMPLE_SECTIONS = frozenset(
    {"basic", "self", "declarations", "other"}
)

SENSITIVE_LABEL_PATTERN = re.compile(
    r"姓名|电话|手机|邮箱|微信|qq|证件|身份证|出生|生日|性别|民族|政治面貌|"
    r"婚姻|地址|户籍|籍贯|生源地|家庭|父亲|母亲|亲属|紧急联系人|证明人|"
    r"name|phone|mobile|email|wechat|identity|id number|birth|gender|address|family",
    re.IGNORECASE,
)

HIGH_RISK_FIELD_PATTERN = re.compile(
    r"证件|身份证|出生|生日|性别|民族|政治面貌|婚姻|健康|疾病|犯罪|不良记录|"
    r"亲属|家庭|紧急联系人|证明人|背景调查|声明|持股|兼职|永久居留|"
    r"identity|id number|birth|gender|marital|health|family|emergency|background check",
    re.IGNORECASE,
)

PROFILE_FACT_LABELS = {
    "display_name": "姓名",
    "email": "邮箱",
    "phone": "联系电话",
    "current_city": "现居城市",
    "github": "GitHub",
    "portfolio_url": "作品集网址",
    "education": "最高学历",
    "major": "专业",
    "graduation_year": "毕业年份",
    "target_roles": "意向岗位",
    "preferred_cities": "期望工作城市",
    "preferred_industries": "优先行业",
    "preferred_work_scenarios": "首选工作场景",
    "salary_target": "核心目标薪资",
    "skills": "专业技能",
    "projects": "项目经历",
    "work_experience": "工作经历",
    "certificates": "证书资质",
    "links": "其他链接",
    "career_goal": "职业目标",
    "capability_summary": "能力概述",
}

PROFILE_FIELD_DISPLAY_LABELS = {
    "display_name": "姓名",
    "email": "邮箱",
    "phone": "联系电话",
    "current_city": "现居城市",
    "github": "GitHub",
    "portfolio_url": "作品集网址",
    "education": "最高学历",
    "major": "专业",
    "graduation_year": "毕业年份",
    "skills": "技能",
    "projects": "项目经历",
    "work_experience": "工作经历",
    "certificates": "证书资质",
    "links": "其他链接",
    "capability_summary": "能力概述",
}

FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "姓名": ("姓名", "全名", "候选人姓名", "name", "full name", "legal name"),
    "联系电话": ("联系电话", "电话", "手机号", "手机号码", "phone", "mobile", "telephone"),
    "邮箱": ("邮箱", "电子邮箱", "电子邮件", "email", "e-mail"),
    "现居城市": ("现居城市", "当前城市", "居住城市", "current city", "city"),
    "现居住地": ("现居住地", "当前居住地", "居住地址", "current location", "address"),
    "证件号码": ("证件号码", "证件号", "身份证号码", "身份证号", "id number", "identity number"),
    "GitHub": ("github", "github地址", "github主页"),
    "作品集网址": ("作品集", "作品集网址", "个人主页", "portfolio", "website"),
    "最高学历": ("最高学历", "学历", "学位", "education", "degree", "qualification"),
    "学校": ("学校", "院校", "毕业院校", "school", "university", "college"),
    "专业": ("专业", "所学专业", "major", "field of study"),
    "毕业年份": ("毕业年份", "毕业时间", "结束时间", "graduation year", "graduation date"),
    "意向岗位": ("意向岗位", "期望岗位", "目标岗位", "target role", "target position"),
    "期望工作城市": ("期望工作城市", "意向城市", "target city", "preferred location"),
    "核心目标薪资": ("核心目标薪资", "期望薪资", "expected salary", "salary expectation"),
    "专业技能": ("专业技能", "技能", "技能特长", "skills", "technical skills"),
    "项目经历": ("项目经历", "项目经验", "projects", "project experience"),
    "工作经历": ("工作经历", "工作经验", "employment history", "work experience"),
    "证书资质": ("证书", "资质证书", "证书资质", "certificates", "certifications"),
}

REQUIRED_COVERAGE = (
    ("name", "姓名", ("姓名",)),
    ("phone", "联系电话", ("联系电话", "电话", "手机号")),
    ("email", "邮箱", ("邮箱", "电子邮箱")),
    ("city", "现居城市", ("现居城市", "现居住地", "当前居住地")),
    ("education", "最高学历", ("最高学历", "学历", "学位")),
    ("major", "专业", ("专业", "所学专业")),
    ("target_role", "意向岗位", ("意向岗位", "期望岗位", "目标岗位")),
    ("skills", "专业技能", ("专业技能", "技能", "技能特长")),
    ("experience", "工作或项目经历", ("工作经历", "项目经历", "实习经历")),
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_text(value: object, *, maximum: int = MAX_FIELD_VALUE_CHARACTERS) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "、".join(
            item for item in (_clean_text(part, maximum=1_000) for part in value) if item
        )[:maximum]
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)[:maximum]
    return str(value).replace("\x00", "").strip()[:maximum]


def _clean_label(value: object) -> str:
    return re.sub(r"[\r\n\t]+", " ", str(value or "")).strip()[:160]


def _normalized_label(value: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", value.casefold())


def _string_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [text for item in value if (text := _clean_text(item, maximum=500))]
    text = _clean_text(value, maximum=2_000)
    return [item.strip() for item in re.split(r"[,，、;；|]", text) if item.strip()]


def _values(values: dict[str, object]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for raw_label, raw_value in values.items():
        label = _clean_label(raw_label)
        value = _clean_text(raw_value)
        if label and value:
            cleaned[label] = value
        if len(cleaned) >= MAX_APPLICATION_FIELDS:
            break
    return cleaned


def _sanitize_sections(raw_sections: object) -> dict[str, list[dict[str, str]]]:
    if not isinstance(raw_sections, dict):
        return {}
    sections: dict[str, list[dict[str, str]]] = {}
    field_count = 0
    for raw_key, raw_section in raw_sections.items():
        key = re.sub(r"[^a-z0-9_-]+", "_", str(raw_key).casefold()).strip("_")[:80]
        if not key or not isinstance(raw_section, dict):
            continue
        records: list[dict[str, str]] = []
        if isinstance(raw_section.get("items"), list):
            for item in raw_section["items"]:
                if not isinstance(item, dict) or not isinstance(item.get("values"), dict):
                    continue
                record = _values(item["values"])
                if record:
                    records.append(record)
                    field_count += len(record)
                if field_count >= MAX_APPLICATION_FIELDS:
                    break
        elif isinstance(raw_section.get("values"), dict):
            record = _values(raw_section["values"])
            if record:
                records.append(record)
                field_count += len(record)
        elif all(not isinstance(value, (dict, list)) for value in raw_section.values()):
            record = _values(raw_section)
            if record:
                records.append(record)
                field_count += len(record)
        if records:
            sections[key] = records
        if field_count >= MAX_APPLICATION_FIELDS:
            break
    return sections


def _profile_sections(profile: CandidateProfile) -> dict[str, list[dict[str, str]]]:
    basic = _values(
        {
            "姓名": profile.display_name,
            "邮箱": profile.email,
            "联系电话": profile.phone,
            "现居城市": profile.current_city,
        }
    )
    intention = _values(
        {
            "意向岗位": profile.target_roles,
            "期望工作城市": profile.preferred_cities,
            "优先行业": profile.preferred_industries,
            "首选工作场景": profile.preferred_work_scenarios,
            "核心目标薪资": (
                f"{profile.salary_target_min_k}-{profile.salary_target_max_k}K"
                if profile.salary_target_min_k or profile.salary_target_max_k
                else ""
            ),
        }
    )
    education = _values(
        {
            "最高学历": profile.education,
            "专业": profile.major,
            "毕业年份": profile.graduation_year,
        }
    )
    links = _values(
        {
            "GitHub": profile.github,
            "作品集网址": profile.portfolio_url,
            "其他链接": profile.links,
        }
    )
    result = {
        "basic": [basic] if basic else [],
        "intention": [intention] if intention else [],
        "education": [education] if education else [],
        "computer": [{"专业技能": "、".join(profile.skills)}] if profile.skills else [],
        "project": [{"项目经历": profile.projects}] if profile.projects else [],
        "work": [{"工作经历": profile.work_experience}] if profile.work_experience else [],
        "certificates": [{"证书资质": profile.certificates}] if profile.certificates else [],
        "links": [links] if links else [],
        "self": (
            [{"能力概述": profile.capability_summary}]
            if profile.capability_summary
            else []
        ),
    }
    return {key: records for key, records in result.items() if records}


def _merge_sections(
    base: dict[str, list[dict[str, str]]],
    overlay: dict[str, list[dict[str, str]]],
) -> dict[str, list[dict[str, str]]]:
    merged = {
        key: [dict(record) for record in records]
        for key, records in base.items()
    }
    for key, records in overlay.items():
        target = merged.setdefault(key, [])
        for index, record in enumerate(records):
            if index >= len(target):
                target.append(dict(record))
            else:
                target[index].update(record)
    return merged


def _section_values(
    sections: dict[str, list[dict[str, str]]]
) -> Iterable[tuple[str, int, str, str]]:
    for section_key, records in sections.items():
        for index, record in enumerate(records):
            for label, value in record.items():
                if value.strip():
                    yield section_key, index, label, value.strip()


def _find_value(
    sections: dict[str, list[dict[str, str]]], aliases: Iterable[str]
) -> str:
    normalized_aliases = {_normalized_label(alias) for alias in aliases}
    for _section, _index, label, value in _section_values(sections):
        if _normalized_label(label) in normalized_aliases:
            return value
    return ""


def _profile_from_sections(
    sections: dict[str, list[dict[str, str]]],
    base: CandidateProfile,
) -> CandidateProfile:
    values = asdict(base)
    mapping = {
        "display_name": ("姓名", "全名", "候选人姓名"),
        "phone": ("联系电话", "电话", "手机号", "手机号码"),
        "email": ("邮箱", "电子邮箱", "电子邮件"),
        "current_city": ("现居城市", "当前城市", "居住城市"),
        "github": ("GitHub", "GitHub地址", "GitHub主页"),
        "portfolio_url": ("作品集网址", "作品集", "个人主页"),
        "education": ("最高学历", "学历"),
        "major": ("专业", "所学专业"),
        "graduation_year": ("毕业年份", "毕业时间", "结束时间"),
        "projects": ("项目经历", "项目经验", "项目内容"),
        "work_experience": ("工作经历", "工作经验", "工作内容"),
        "certificates": ("证书资质", "证书", "证书名称"),
        "capability_summary": ("能力概述", "自我评价", "自我描述"),
    }
    for field_name, aliases in mapping.items():
        detected = _find_value(sections, aliases)
        if detected and not _clean_text(values.get(field_name)):
            if field_name == "graduation_year":
                year = re.search(r"(?:19|20)\d{2}", detected)
                detected = year.group(0) if year else detected[:20]
            values[field_name] = detected
    if not values.get("skills"):
        values["skills"] = _string_list(
            _find_value(sections, ("专业技能", "技能", "技能特长", "核心技能"))
        )
    profile = CandidateProfile.from_dict(values)
    return profile


def _detected_labels(sections: dict[str, list[dict[str, str]]]) -> list[str]:
    labels: list[str] = []
    seen: set[str] = set()
    for _section, _index, label, _value in _section_values(sections):
        normalized = _normalized_label(label)
        if normalized and normalized not in seen:
            labels.append(label)
            seen.add(normalized)
    return labels[:120]


def _aliases_for_label(label: str) -> tuple[str, ...]:
    normalized = _normalized_label(label)
    for canonical, aliases in FIELD_ALIASES.items():
        normalized_aliases = {
            _normalized_label(item) for item in (canonical, *aliases)
        }
        if normalized in normalized_aliases:
            return tuple(dict.fromkeys((canonical, *aliases, label)))
    return (label,)


def _merge_missing_candidate_facts(
    current: CandidateProfile,
    imported: CandidateProfile,
) -> CandidateProfile:
    """Fill empty facts without letting a resume import rewrite preferences."""

    merged = asdict(current)
    imported_values = asdict(imported)
    excluded = {"profile_id", "updated_at", *CANDIDATE_PREFERENCE_FIELDS}
    for field_name, imported_value in imported_values.items():
        if field_name in excluded or imported_value in (None, "", []):
            continue
        current_value = merged.get(field_name)
        if current_value in (None, "", []):
            merged[field_name] = imported_value
    merged["profile_id"] = current.profile_id
    merged["updated_at"] = current.updated_at
    return CandidateProfile.from_dict(merged)


def _sections_from_profile_document(profile: CandidateProfile) -> dict[str, list[dict[str, str]]]:
    return _profile_sections(profile)


class CandidateApplicationProfileService:
    """Local resume-to-form profile with masked UI projections and review gates."""

    def __init__(self, repository: CareerRepository, database_path: Path | None = None) -> None:
        self.repository = repository
        self.database_path = (
            database_path
            or repository.path.with_name("candidate_application_profile.sqlite3")
        ).resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS application_profile_documents (
                    profile_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL,
                    sections_json TEXT NOT NULL,
                    attachments_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS application_profile_imports (
                    draft_id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    source_filename TEXT NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    profile_json TEXT NOT NULL,
                    sections_json TEXT NOT NULL,
                    detected_labels_json TEXT NOT NULL,
                    warnings_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    applied_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_application_profile_imports_profile
                ON application_profile_imports(profile_id, created_at DESC, draft_id DESC);
                """
            )

    @staticmethod
    def _validate_source(path: Path) -> Path:
        resolved = path.resolve(strict=True)
        if resolved.suffix.casefold() not in SUPPORTED_SUFFIXES:
            raise ValueError("网申资料仅支持 TXT、Markdown、JSON、DOCX 和 PDF")
        size = resolved.stat().st_size
        if size < 1 or size > MAX_DOCUMENT_BYTES:
            raise ValueError("网申资料文件必须大于 0 且不超过 20MB")
        return resolved

    def create_import_draft(self, path: Path, profile_id: str = "primary") -> dict[str, Any]:
        source = self._validate_source(path)
        base = self.repository.load_profile(profile_id)
        warnings: list[str] = []
        sections: dict[str, list[dict[str, str]]] = {}
        profile = base
        if source.suffix.casefold() == ".json":
            try:
                raw = json.loads(source.read_text(encoding="utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("网申资料 JSON 格式无效") from exc
            if not isinstance(raw, dict):
                raise ValueError("网申资料 JSON 根节点必须是对象")
            profile_v2 = raw.get("profileV2")
            if isinstance(profile_v2, dict) and isinstance(profile_v2.get("sections"), dict):
                sections = _sanitize_sections(profile_v2["sections"])
                profile = _profile_from_sections(sections, base)
                warnings.append("已兼容导入 OpenJobAutofill 本机资料格式；具体字段仍需本人确认。")
            elif raw.get("format") == APPLICATION_PROFILE_EXPORT_FORMAT and isinstance(raw.get("sections"), dict):
                sections = _sanitize_sections(raw["sections"])
                profile = _profile_from_sections(sections, base)
            else:
                document_draft = build_profile_document_draft(source, base)
                profile = document_draft.profile
                sections = _sections_from_profile_document(profile)
                warnings.extend(document_draft.warnings)
        else:
            document_draft = build_profile_document_draft(source, base)
            profile = document_draft.profile
            sections = _sections_from_profile_document(profile)
            warnings.extend(document_draft.warnings)
        labels = _detected_labels(sections)
        if not labels:
            raise ValueError("没有从文件中识别到可用于网申的资料字段")
        content = source.read_bytes()
        draft_id = f"app_profile_{uuid4().hex}"
        timestamp = utc_now_iso()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO application_profile_imports(
                    draft_id, profile_id, source_filename, source_sha256,
                    source_path, profile_json, sections_json,
                    detected_labels_json, warnings_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?)
                """,
                (
                    draft_id,
                    profile_id,
                    source.name,
                    sha256(content).hexdigest(),
                    str(source),
                    json.dumps(profile.to_dict(), ensure_ascii=False, sort_keys=True),
                    json.dumps(sections, ensure_ascii=False, sort_keys=True),
                    json.dumps(labels, ensure_ascii=False),
                    json.dumps(warnings, ensure_ascii=False),
                    timestamp,
                ),
            )
        return self.workspace(profile_id)

    def _document(self, profile_id: str) -> tuple[int, dict[str, list[dict[str, str]]], list[dict[str, Any]], str]:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT version, sections_json, attachments_json, updated_at
                FROM application_profile_documents WHERE profile_id = ?
                """,
                (profile_id,),
            ).fetchone()
        if row is None:
            return 0, {}, [], ""
        sections = json.loads(str(row["sections_json"]))
        attachments = json.loads(str(row["attachments_json"]))
        return int(row["version"]), sections, attachments, str(row["updated_at"])

    def apply_import(self, draft_id: str, *, confirmed: bool) -> dict[str, Any]:
        if not confirmed:
            raise PermissionError("应用网申资料前必须由本人确认")

        # Persist candidate facts first so a validation/storage failure cannot leave
        # an import marked as applied.  Only empty facts are filled; mutable search
        # preferences remain under their own versioned editor.
        with self._connection() as connection:
            initial_row = connection.execute(
                "SELECT * FROM application_profile_imports WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
        if initial_row is None:
            raise LookupError("未找到网申资料导入草稿")
        if initial_row["status"] != "draft":
            raise ValueError("网申资料导入草稿已经处理")
        imported_profile = CandidateProfile.from_dict(
            json.loads(str(initial_row["profile_json"]))
        )
        current_profile = self.repository.load_profile(imported_profile.profile_id)
        merged_profile = _merge_missing_candidate_facts(
            current_profile,
            imported_profile,
        )
        self.repository.save_profile_facts(merged_profile)

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM application_profile_imports WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise LookupError("未找到网申资料导入草稿")
            if row["status"] != "draft":
                raise ValueError("网申资料导入草稿已经处理")
            profile_id = str(row["profile_id"])
            current_row = connection.execute(
                """
                SELECT version, sections_json, attachments_json
                FROM application_profile_documents WHERE profile_id = ?
                """,
                (profile_id,),
            ).fetchone()
            version = int(current_row["version"]) if current_row else 0
            existing_sections = (
                json.loads(str(current_row["sections_json"])) if current_row else {}
            )
            attachments = (
                json.loads(str(current_row["attachments_json"])) if current_row else []
            )
            imported_sections = json.loads(str(row["sections_json"]))
            merged_sections = _merge_sections(existing_sections, imported_sections)
            source_sha = str(row["source_sha256"])
            if not any(item.get("sha256") == source_sha for item in attachments):
                attachments.append(
                    {
                        "filename": str(row["source_filename"]),
                        "sha256": source_sha,
                        "path": str(row["source_path"]),
                        "kind": "resume_source",
                        "createdAt": utc_now_iso(),
                    }
                )
            timestamp = utc_now_iso()
            connection.execute(
                """
                INSERT INTO application_profile_documents(
                    profile_id, version, sections_json, attachments_json, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    version = excluded.version,
                    sections_json = excluded.sections_json,
                    attachments_json = excluded.attachments_json,
                    updated_at = excluded.updated_at
                """,
                (
                    profile_id,
                    version + 1,
                    json.dumps(merged_sections, ensure_ascii=False, sort_keys=True),
                    json.dumps(attachments, ensure_ascii=False, sort_keys=True),
                    timestamp,
                ),
            )
            connection.execute(
                """
                UPDATE application_profile_imports
                SET status = 'applied', applied_at = ? WHERE draft_id = ?
                """,
                (timestamp, draft_id),
            )
        return self.workspace(merged_profile.profile_id)

    def _pending_import(self, profile_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT draft_id, source_filename, detected_labels_json,
                       warnings_json, created_at
                FROM application_profile_imports
                WHERE profile_id = ? AND status = 'draft'
                ORDER BY created_at DESC, draft_id DESC LIMIT 1
                """,
                (profile_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "draftId": str(row["draft_id"]),
            "sourceFilename": str(row["source_filename"]),
            "detectedLabels": json.loads(str(row["detected_labels_json"])),
            "warnings": json.loads(str(row["warnings_json"])),
            "createdAt": str(row["created_at"]),
            "valuesIncluded": False,
        }

    def _combined(self, profile_id: str) -> tuple[dict[str, list[dict[str, str]]], list[dict[str, Any]], int, str]:
        profile = self.repository.load_profile(profile_id)
        version, overlay, attachments, updated_at = self._document(profile_id)
        return _merge_sections(_profile_sections(profile), overlay), attachments, version, updated_at

    def workspace(self, profile_id: str = "primary") -> dict[str, Any]:
        sections, attachments, version, updated_at = self._combined(profile_id)
        section_payloads: list[dict[str, Any]] = []
        known_keys = list(SECTION_ORDER) + sorted(set(sections) - set(SECTION_ORDER))
        for section_key in known_keys:
            records = sections.get(section_key, [])
            fields: list[dict[str, Any]] = []
            for item_index, record in enumerate(records):
                for label, value in record.items():
                    if not value.strip():
                        continue
                    fields.append(
                        {
                            "label": label,
                            "itemIndex": item_index,
                            "status": "saved",
                            "sensitive": bool(SENSITIVE_LABEL_PATTERN.search(label)),
                            "valuePreview": "已保存" if SENSITIVE_LABEL_PATTERN.search(label) else "已提取",
                        }
                    )
            if fields:
                section_payloads.append(
                    {
                        "key": section_key,
                        "label": SECTION_LABELS.get(section_key, section_key),
                        "itemCount": len(records),
                        "fieldCount": len(fields),
                        "fields": fields,
                    }
                )
        missing: list[dict[str, str]] = []
        for key, label, aliases in REQUIRED_COVERAGE:
            if not _find_value(sections, aliases):
                missing.append({"key": key, "label": label})
        if not attachments:
            missing.append({"key": "resume_attachment", "label": "可上传的简历文件"})
        total = len(REQUIRED_COVERAGE) + 1
        completion = round((total - len(missing)) * 100 / total)
        return {
            "contractVersion": APPLICATION_PROFILE_CONTRACT,
            "profileId": profile_id,
            "version": version,
            "completionPercent": completion,
            "readyFieldCount": sum(item["fieldCount"] for item in section_payloads),
            "sectionCount": len(section_payloads),
            "attachmentCount": len(attachments),
            "sections": section_payloads,
            "missingRequired": missing,
            "pendingImport": self._pending_import(profile_id),
            "updatedAt": updated_at,
            "privacy": {
                "storage": "local_only",
                "actualValuesIncludedInWorkspace": False,
                "candidateNameDisplayed": False,
            },
            "safety": {
                "externalWritePerformed": False,
                "finalSubmitEnabled": False,
                "reviewRequiredBeforeApply": True,
            },
        }

    def mapping_preview(self, form_fields: list[dict[str, object]], profile_id: str = "primary") -> dict[str, Any]:
        if len(form_fields) > 200:
            raise ValueError("单次最多预览 200 个网申字段")
        sections, _attachments, _version, _updated_at = self._combined(profile_id)
        catalog: list[tuple[str, str, str]] = []
        for section_key, _index, label, value in _section_values(sections):
            aliases = _aliases_for_label(label)
            for alias in aliases:
                catalog.append((_normalized_label(alias), label, section_key))
            catalog.append((_normalized_label(label), label, section_key))
        results: list[dict[str, Any]] = []
        for index, raw in enumerate(form_fields):
            if not isinstance(raw, dict):
                raise ValueError("网申字段必须是对象")
            field_id = _clean_text(raw.get("fieldId") or raw.get("id") or f"field_{index}", maximum=120)
            label = _clean_label(raw.get("label") or raw.get("name") or raw.get("placeholder"))
            required = raw.get("required") is True
            identity = " ".join(
                _clean_text(raw.get(key), maximum=300)
                for key in ("label", "name", "placeholder", "section")
            )
            normalized = _normalized_label(identity)
            best: tuple[float, str, str] | None = None
            for alias, source_label, section_key in catalog:
                if not alias or not normalized:
                    continue
                score = 0.0
                if alias == normalized:
                    score = 0.98
                elif alias in normalized or normalized in alias:
                    score = 0.9 if min(len(alias), len(normalized)) >= 2 else 0.0
                if score and (best is None or score > best[0]):
                    best = (score, source_label, section_key)
            high_risk = bool(HIGH_RISK_FIELD_PATTERN.search(identity))
            if best is None:
                action = "missing_required" if required else "unmatched"
                source_label = ""
                source_section = ""
                confidence = 0
            else:
                confidence, source_label, source_section = best
                action = "review_required" if high_risk or confidence < 0.86 else "auto_fill"
            results.append(
                {
                    "fieldId": field_id,
                    "label": label or "未命名字段",
                    "required": required,
                    "sourceLabel": source_label,
                    "sourceSection": SECTION_LABELS.get(source_section, source_section),
                    "confidence": round(confidence, 2),
                    "action": action,
                    "highRisk": high_risk,
                    "valueIncluded": False,
                }
            )
        return {
            "contractVersion": "candidate_application_mapping_preview_v1",
            "fields": results,
            "summary": {
                "total": len(results),
                "autoFill": sum(item["action"] == "auto_fill" for item in results),
                "reviewRequired": sum(item["action"] == "review_required" for item in results),
                "missingRequired": sum(item["action"] == "missing_required" for item in results),
                "unmatched": sum(item["action"] == "unmatched" for item in results),
            },
            "actualValuesIncluded": False,
            "externalWritePerformed": False,
            "finalSubmitEnabled": False,
        }

    def extension_export(self, profile_id: str = "primary") -> dict[str, Any]:
        sections, attachments, version, updated_at = self._combined(profile_id)
        return {
            "format": APPLICATION_PROFILE_EXPORT_FORMAT,
            "version": 1,
            "profileVersion": version,
            "exportedAt": utc_now_iso(),
            "updatedAt": updated_at,
            "sections": {
                key: {
                    "title": SECTION_LABELS.get(key, key),
                    "items": [{"values": record} for record in records],
                }
                for key, records in sections.items()
            },
            "attachments": [
                {
                    "filename": item.get("filename", ""),
                    "sha256": item.get("sha256", ""),
                    "kind": item.get("kind", "resume_source"),
                    "pathIncluded": False,
                }
                for item in attachments
            ],
            "safety": {
                "localOnly": True,
                "finalSubmitEnabled": False,
                "reviewRequired": True,
            },
        }

    def openjobautofill_export(self, profile_id: str = "primary") -> dict[str, Any]:
        """Build an importable backup for the pinned MIT OpenJobAutofill fork."""

        sections, _attachments, _version, updated_at = self._combined(profile_id)
        exported_at = utc_now_iso()
        profile_sections: dict[str, dict[str, Any]] = {}
        custom_sections: list[dict[str, Any]] = []
        for key, records in sections.items():
            title = SECTION_LABELS.get(key, key)
            if key in OPENJOB_AUTOFILL_REPEAT_SECTIONS:
                profile_sections[key] = {
                    "key": key,
                    "title": title,
                    "kind": "repeat",
                    "items": [
                        {
                            "title": f"{title} {index + 1}",
                            "values": dict(record),
                            "custom": [],
                        }
                        for index, record in enumerate(records)
                        if record
                    ],
                }
                continue
            merged_values = {
                label: value
                for record in records
                for label, value in record.items()
                if value.strip()
            }
            section = {
                "key": key,
                "title": title,
                "kind": "simple",
                "values": merged_values,
                "custom": [],
            }
            if key in OPENJOB_AUTOFILL_SIMPLE_SECTIONS:
                profile_sections[key] = section
            elif merged_values:
                custom_sections.append(section)
        return {
            "format": OPENJOB_AUTOFILL_EXPORT_FORMAT,
            "version": 1,
            "exportedAt": exported_at,
            "profileV2": {
                "schemaVersion": 2,
                "updatedAt": updated_at or exported_at,
                "sections": profile_sections,
                "customSections": custom_sections,
            },
        }

    def write_extension_export(self, profile_id: str = "primary") -> dict[str, Any]:
        """Write the explicit extension handoff beside the D-local database."""

        payload = self.extension_export(profile_id)
        export_directory = (
            self.database_path.parent / "exports" / "job_application_autofill"
        ).resolve()
        export_directory.mkdir(parents=True, exist_ok=True)
        target = export_directory / "candidate-application-profile.json"
        temporary = export_directory / f".{target.name}.{uuid4().hex}.tmp"
        encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        temporary.write_bytes(encoded)
        temporary.replace(target)
        return {
            "filename": target.name,
            "localPath": str(target),
            "byteCount": len(encoded),
            "profileVersion": payload["profileVersion"],
            "writtenAt": utc_now_iso(),
            "actualValuesIncludedInResponse": False,
            "candidateNameDisplayed": False,
            "externalWritePerformed": False,
            "finalSubmitEnabled": False,
        }

    def write_openjobautofill_export(self, profile_id: str = "primary") -> dict[str, Any]:
        """Write the OSS-compatible handoff beside the D-local database."""

        payload = self.openjobautofill_export(profile_id)
        export_directory = (
            self.database_path.parent / "exports" / "job_application_autofill"
        ).resolve()
        export_directory.mkdir(parents=True, exist_ok=True)
        target = export_directory / "网申助手资料.json"
        legacy_target = export_directory / "openjobautofill-profile.json"
        temporary = export_directory / f".{target.name}.{uuid4().hex}.tmp"
        encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        temporary.write_bytes(encoded)
        temporary.replace(target)
        if legacy_target.is_file():
            legacy_target.unlink()
        return {
            "filename": target.name,
            "localPath": str(target),
            "byteCount": len(encoded),
            "profileVersion": self._document(profile_id)[0],
            "writtenAt": utc_now_iso(),
            "format": OPENJOB_AUTOFILL_EXPORT_FORMAT,
            "upstream": {
                "name": "OpenJobAutofill",
                "license": "MIT",
                "pinnedCommit": "005eda98841b3671ead615ebfde5922f0dfd7c36",
            },
            "actualValuesIncludedInResponse": False,
            "candidateNameDisplayed": False,
            "externalWritePerformed": False,
            "finalSubmitEnabled": False,
        }
