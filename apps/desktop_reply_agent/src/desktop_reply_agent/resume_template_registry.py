from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
from typing import Any, Iterable

from .resume_models import RESUME_SECTION_KINDS, ResumeContent


RESUME_TEMPLATE_REGISTRY_VERSION = 1
RESUME_RENDER_PLAN_CONTRACT_VERSION = "resume_render_plan_v1"
RESUME_DENSITIES = frozenset({"comfortable", "compact"})
RESUME_ATS_LEVELS = frozenset({"strict", "compatible", "human_reading"})
_DEFAULT_SECTION_ORDER = (
    "identity",
    "summary",
    "skills",
    "project",
    "work",
    "research",
    "education",
    "certificate",
    "links",
    "other",
)
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
_SECTION_LABELS = {
    "identity": "个人信息",
    "summary": "个人概述",
    "education": "教育背景",
    "skills": "核心技能",
    "project": "项目经历",
    "research": "论文与研究",
    "work": "工作与实习经历",
    "certificate": "证书与荣誉",
    "links": "作品与链接",
    "other": "其他经历",
}


def _canonical_json(payload: object) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


@dataclass(frozen=True, slots=True)
class ResumeTemplateDefinition:
    template_id: str
    display_name: str
    description: str
    audience: str
    ats_level: str
    column_count: int
    supports_photo: bool
    default_density: str
    default_font_size_pt: float
    default_theme_color: str
    allowed_theme_colors: tuple[str, ...]
    page_margin_mm: tuple[float, float, float, float]
    section_order: tuple[str, ...] = _DEFAULT_SECTION_ORDER
    design_notes: tuple[str, ...] = field(default_factory=tuple)

    def validate(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_]{2,63}", self.template_id):
            raise ValueError("简历模板标识必须是明确的snake_case名称")
        if not self.display_name.strip() or not self.description.strip():
            raise ValueError("简历模板名称和说明不能为空")
        if self.ats_level not in RESUME_ATS_LEVELS:
            raise ValueError("简历模板ATS等级无效")
        if self.column_count not in {1, 2}:
            raise ValueError("简历模板只能使用单栏或双栏")
        if self.ats_level == "strict" and (
            self.column_count != 1 or self.supports_photo
        ):
            raise ValueError("严格ATS模板必须是无照片单栏")
        if self.default_density not in RESUME_DENSITIES:
            raise ValueError("简历模板默认密度无效")
        if not 9 <= self.default_font_size_pt <= 12:
            raise ValueError("简历模板默认正文字号必须在9到12磅之间")
        colors = tuple(value.casefold() for value in self.allowed_theme_colors)
        if (
            not colors
            or any(not _HEX_COLOR.fullmatch(value) for value in colors)
            or len(set(colors)) != len(colors)
            or self.default_theme_color.casefold() not in colors
        ):
            raise ValueError("简历模板主题色配置无效")
        if len(self.page_margin_mm) != 4 or any(
            not 8 <= value <= 30 for value in self.page_margin_mm
        ):
            raise ValueError("简历模板A4页边距必须在8到30毫米之间")
        if (
            len(set(self.section_order)) != len(self.section_order)
            or set(self.section_order) != set(RESUME_SECTION_KINDS)
        ):
            raise ValueError("简历模板章节顺序必须完整且不重复")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "templateId": self.template_id,
            "displayName": self.display_name,
            "description": self.description,
            "audience": self.audience,
            "atsLevel": self.ats_level,
            "columnCount": self.column_count,
            "supportsPhoto": self.supports_photo,
            "defaultDensity": self.default_density,
            "defaultFontSizePt": self.default_font_size_pt,
            "defaultThemeColor": self.default_theme_color.casefold(),
            "allowedThemeColors": [
                value.casefold() for value in self.allowed_theme_colors
            ],
            "page": {
                "size": "A4",
                "widthMm": 210,
                "heightMm": 297,
                "marginMm": list(self.page_margin_mm),
            },
            "sectionOrder": list(self.section_order),
            "designNotes": list(self.design_notes),
        }


@dataclass(frozen=True, slots=True)
class ResumeAppearanceSettings:
    template_id: str = "ats_single_column"
    font_size_pt: float | None = None
    density: str = ""
    theme_color: str = ""
    hidden_sections: tuple[str, ...] = field(default_factory=tuple)
    section_order: tuple[str, ...] = field(default_factory=tuple)
    photo_enabled: bool = False


@dataclass(frozen=True, slots=True)
class ResumeRenderPlan:
    template: ResumeTemplateDefinition
    content_schema_version: int
    target_job_title: str
    target_company: str
    font_size_pt: float
    density: str
    theme_color: str
    photo_enabled: bool
    section_order: tuple[str, ...]
    blocks: tuple[dict[str, Any], ...]
    source_content_hash: str
    render_fingerprint: str

    @property
    def fact_refs(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    str(reference)
                    for block in self.blocks
                    for reference in block.get("factRefs", [])
                }
            )
        )

    @property
    def presentation_mode(self) -> str:
        return "ats" if self.template.ats_level == "strict" else "human_reading"

    @property
    def style_tokens(self) -> dict[str, Any]:
        compact = self.density == "compact"
        return {
            "fontFamily": ["Microsoft YaHei", "微软雅黑", "Noto Sans CJK SC", "sans-serif"],
            "bodyFontSizePt": self.font_size_pt,
            "bodyLineHeight": 1.2 if compact else 1.38,
            "titleFontSizePt": self.font_size_pt + 6,
            "sectionHeadingFontSizePt": self.font_size_pt + 2,
            "paragraphSpaceAfterPt": 3 if compact else 5,
            "sectionSpaceBeforePt": 5 if compact else 8,
            "themeColor": self.theme_color,
            "headingKeepWithNext": True,
            "paragraphWidowOrphanControl": True,
        }

    @property
    def sections(self) -> tuple[dict[str, Any], ...]:
        result: list[dict[str, Any]] = []
        for section_kind in self.section_order:
            section_blocks = tuple(
                block
                for block in self.blocks
                if block["sectionKind"] == section_kind
            )
            if not section_blocks:
                continue
            result.append(
                {
                    "sectionKind": section_kind,
                    "label": _SECTION_LABELS[section_kind],
                    "blocks": [dict(block) for block in section_blocks],
                }
            )
        return tuple(result)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contractVersion": RESUME_RENDER_PLAN_CONTRACT_VERSION,
            "registryVersion": RESUME_TEMPLATE_REGISTRY_VERSION,
            "template": self.template.to_dict(),
            "contentSchemaVersion": self.content_schema_version,
            "targetJobTitle": self.target_job_title,
            "targetCompany": self.target_company,
            "appearance": {
                "fontSizePt": self.font_size_pt,
                "density": self.density,
                "themeColor": self.theme_color,
                "photoEnabled": self.photo_enabled,
                "sectionOrder": list(self.section_order),
            },
            "presentationMode": self.presentation_mode,
            "styleTokens": self.style_tokens,
            "sections": [dict(section) for section in self.sections],
            "blocks": [dict(block) for block in self.blocks],
            "orderedBlockIds": [str(block["blockId"]) for block in self.blocks],
            "factRefs": list(self.fact_refs),
            "sourceContentHash": self.source_content_hash,
            "renderFingerprint": self.render_fingerprint,
        }


class ResumeTemplateRegistry:
    def __init__(
        self,
        templates: Iterable[ResumeTemplateDefinition] | None = None,
    ) -> None:
        definitions = tuple(templates or default_resume_templates())
        if not definitions:
            raise ValueError("简历模板注册表不能为空")
        for definition in definitions:
            definition.validate()
        by_id = {definition.template_id: definition for definition in definitions}
        if len(by_id) != len(definitions):
            raise ValueError("简历模板标识不能重复")
        self._definitions = definitions
        self._by_id = by_id

    def list_templates(self) -> tuple[ResumeTemplateDefinition, ...]:
        return self._definitions

    def get(self, template_id: str) -> ResumeTemplateDefinition:
        normalized = template_id.strip()
        try:
            return self._by_id[normalized]
        except KeyError as exc:
            raise ValueError(f"未知简历模板：{normalized or 'empty'}") from exc

    def workspace_contract(self) -> dict[str, Any]:
        return {
            "contractVersion": "resume_template_registry_v1",
            "registryVersion": RESUME_TEMPLATE_REGISTRY_VERSION,
            "templates": [
                definition.to_dict() for definition in self._definitions
            ],
            "safety": {
                "templateChangesFacts": False,
                "webDocxPdfShareOneRenderPlan": True,
                "atsTextMustRemainSelectable": True,
                "externalWrite": False,
            },
        }

    def build_render_plan(
        self,
        content: ResumeContent,
        settings: ResumeAppearanceSettings | None = None,
    ) -> ResumeRenderPlan:
        content.validate()
        appearance = settings or ResumeAppearanceSettings(
            template_id=content.template_id
        )
        template = self.get(appearance.template_id or content.template_id)
        font_size = (
            template.default_font_size_pt
            if appearance.font_size_pt is None
            else float(appearance.font_size_pt)
        )
        if not 9 <= font_size <= 12:
            raise ValueError("简历正文字号必须在9到12磅之间")
        density = appearance.density or template.default_density
        if density not in RESUME_DENSITIES:
            raise ValueError("简历密度设置无效")
        theme_color = (
            appearance.theme_color or template.default_theme_color
        ).casefold()
        if theme_color not in {
            value.casefold() for value in template.allowed_theme_colors
        }:
            raise ValueError("所选模板不支持该主题色")
        hidden_sections = set(appearance.hidden_sections)
        if not hidden_sections <= set(RESUME_SECTION_KINDS):
            raise ValueError("简历隐藏章节包含未知类型")
        requested_order = tuple(appearance.section_order)
        if requested_order:
            if (
                len(set(requested_order)) != len(requested_order)
                or not set(requested_order) <= set(RESUME_SECTION_KINDS)
            ):
                raise ValueError("简历章节顺序包含重复或未知类型")
            section_order = requested_order + tuple(
                value
                for value in template.section_order
                if value not in requested_order
            )
        else:
            # A saved revision is the durable owner of user-adjusted module
            # order.  Preserve its first section occurrence, then append
            # template-only sections so a later-added block still has a stable
            # destination.  This keeps default and formal render plans aligned
            # with the immutable revision instead of silently restoring the
            # template order after save.
            content_section_order = tuple(
                dict.fromkeys(block.section_kind for block in content.blocks)
            )
            section_order = content_section_order + tuple(
                value
                for value in template.section_order
                if value not in content_section_order
            )
        photo_enabled = bool(appearance.photo_enabled)
        if photo_enabled and not template.supports_photo:
            raise ValueError("所选模板不支持照片")

        source_payload = content.to_dict()
        source_content_hash = sha256(
            _canonical_json(source_payload).encode("utf-8")
        ).hexdigest()
        order_index = {
            section_kind: index
            for index, section_kind in enumerate(section_order)
        }
        indexed_blocks = [
            (index, block)
            for index, block in enumerate(content.blocks)
            if block.visible and block.section_kind not in hidden_sections
        ]
        indexed_blocks.sort(
            key=lambda item: (order_index[item[1].section_kind], item[0])
        )
        blocks = tuple(block.to_dict() for _, block in indexed_blocks)
        style_tokens = {
            "fontFamily": [
                "Microsoft YaHei",
                "微软雅黑",
                "Noto Sans CJK SC",
                "sans-serif",
            ],
            "bodyFontSizePt": font_size,
            "bodyLineHeight": 1.2 if density == "compact" else 1.38,
            "titleFontSizePt": font_size + 6,
            "sectionHeadingFontSizePt": font_size + 2,
            "paragraphSpaceAfterPt": 3 if density == "compact" else 5,
            "sectionSpaceBeforePt": 5 if density == "compact" else 8,
            "themeColor": theme_color,
            "headingKeepWithNext": True,
            "paragraphWidowOrphanControl": True,
        }
        render_payload = {
            "contractVersion": RESUME_RENDER_PLAN_CONTRACT_VERSION,
            "registryVersion": RESUME_TEMPLATE_REGISTRY_VERSION,
            "template": template.to_dict(),
            "fontSizePt": font_size,
            "density": density,
            "themeColor": theme_color,
            "photoEnabled": photo_enabled,
            "sectionOrder": section_order,
            "styleTokens": style_tokens,
            "blocks": blocks,
            "sourceContentHash": source_content_hash,
        }
        render_fingerprint = sha256(
            _canonical_json(render_payload).encode("utf-8")
        ).hexdigest()
        return ResumeRenderPlan(
            template=template,
            content_schema_version=content.schema_version,
            target_job_title=content.target_job_title,
            target_company=content.target_company,
            font_size_pt=font_size,
            density=density,
            theme_color=theme_color,
            photo_enabled=photo_enabled,
            section_order=section_order,
            blocks=blocks,
            source_content_hash=source_content_hash,
            render_fingerprint=render_fingerprint,
        )


def default_resume_templates() -> tuple[ResumeTemplateDefinition, ...]:
    neutral = ("#111827", "#374151")
    blue = ("#1d4ed8", "#0f4c81", "#334155")
    research = ("#4338ca", "#0f766e", "#374151")
    industry = ("#0f4c81", "#7c3f00", "#374151")
    return (
        ResumeTemplateDefinition(
            template_id="ats_single_column",
            display_name="ATS 单栏投递版",
            description="标准章节、无照片和稳定文本顺序，优先保证机器解析。",
            audience="ATS 与招聘系统",
            ats_level="strict",
            column_count=1,
            supports_photo=False,
            default_density="comfortable",
            default_font_size_pt=10.5,
            default_theme_color=neutral[0],
            allowed_theme_colors=neutral,
            page_margin_mm=(16, 18, 16, 18),
            design_notes=("无表格", "无浮动图形", "文字可选择"),
        ),
        ResumeTemplateDefinition(
            template_id="professional_blue_business",
            display_name="专业蓝商务版",
            description="克制蓝色层级与单栏正文，兼顾专业感和解析稳定性。",
            audience="企业招聘者与业务负责人",
            ats_level="compatible",
            column_count=1,
            supports_photo=True,
            default_density="comfortable",
            default_font_size_pt=10.5,
            default_theme_color=blue[0],
            allowed_theme_colors=blue,
            page_margin_mm=(15, 17, 15, 17),
            design_notes=("细分隔线", "色彩不承载唯一语义"),
        ),
        ResumeTemplateDefinition(
            template_id="technical_project_compact",
            display_name="技术项目紧凑版",
            description="提高项目、技术栈与工程成果密度，保留清晰的阅读节奏。",
            audience="技术负责人和工程面试官",
            ats_level="compatible",
            column_count=1,
            supports_photo=False,
            default_density="compact",
            default_font_size_pt=9.5,
            default_theme_color=blue[2],
            allowed_theme_colors=blue,
            page_margin_mm=(12, 14, 12, 14),
            section_order=(
                "identity",
                "summary",
                "skills",
                "project",
                "work",
                "research",
                "education",
                "certificate",
                "links",
                "other",
            ),
            design_notes=("项目优先", "不使用技能进度条"),
        ),
        ResumeTemplateDefinition(
            template_id="research_publication_focus",
            display_name="科研 / 论文强化版",
            description="优先呈现研究主题、论文、方法与可核验实验成果。",
            audience="研究岗位和算法团队",
            ats_level="compatible",
            column_count=1,
            supports_photo=False,
            default_density="comfortable",
            default_font_size_pt=10.0,
            default_theme_color=research[0],
            allowed_theme_colors=research,
            page_margin_mm=(15, 17, 15, 17),
            section_order=(
                "identity",
                "summary",
                "research",
                "project",
                "skills",
                "work",
                "education",
                "certificate",
                "links",
                "other",
            ),
            design_notes=("研究与出版物优先", "保留事实引用"),
        ),
        ResumeTemplateDefinition(
            template_id="traditional_industry_ai_transition",
            display_name="传统行业 AI 转型版",
            description="突出业务场景、流程改造、可靠性与落地结果。",
            audience="制造、零售、物流等行业智能化团队",
            ats_level="compatible",
            column_count=1,
            supports_photo=True,
            default_density="comfortable",
            default_font_size_pt=10.5,
            default_theme_color=industry[0],
            allowed_theme_colors=industry,
            page_margin_mm=(15, 18, 15, 18),
            section_order=(
                "identity",
                "summary",
                "work",
                "project",
                "skills",
                "research",
                "education",
                "certificate",
                "links",
                "other",
            ),
            design_notes=("业务结果优先", "企业诉求不得变成候选人事实"),
        ),
    )
