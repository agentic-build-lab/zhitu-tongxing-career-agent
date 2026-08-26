from __future__ import annotations

from hashlib import sha256
from html import escape
from io import BytesIO
import json
import os
from pathlib import Path
import re
from typing import Callable, Iterable
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .resume_models import ResumeContent, ResumeRevision
from .resume_template_registry import (
    ResumeAppearanceSettings,
    ResumeRenderPlan,
    ResumeTemplateRegistry,
)


SUPPORTED_EXPORT_FORMATS = frozenset({"markdown", "docx", "pdf"})
SECTION_LABELS = {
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


def _project_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _safe_name(value: str, fallback: str = "resume") -> str:
    normalized = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", value.strip())
    normalized = re.sub(r"\s+", "_", normalized).strip(" ._")
    return normalized[:100] or fallback


def _normalized_readback(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


def render_resume_markdown(
    content: ResumeContent,
    *,
    review_copy: bool = False,
    appearance: ResumeAppearanceSettings | None = None,
    registry: ResumeTemplateRegistry | None = None,
) -> str:
    plan = (registry or ResumeTemplateRegistry()).build_render_plan(
        content,
        appearance,
    )
    return render_resume_plan_markdown(plan, review_copy=review_copy)


def render_resume_plan_markdown(
    plan: ResumeRenderPlan,
    *,
    review_copy: bool = False,
) -> str:
    """Render the same semantic plan consumed by Web, DOCX and PDF."""

    visible = list(plan.blocks)
    lines: list[str] = []
    if review_copy:
        lines.extend(("> 待事实核对的简历预览，不可直接用于投递。", ""))
    identity = [block for block in visible if block["sectionKind"] == "identity"]
    if identity:
        lines.extend((f"# {identity[0]['text']}", ""))
        for block in identity[1:]:
            lines.extend((str(block["text"]), ""))
    if plan.target_job_title:
        target = f"目标岗位：{plan.target_job_title}"
        if plan.target_company:
            target += f"｜{plan.target_company}"
        lines.extend((target, ""))
    remaining = [block for block in visible if block["sectionKind"] != "identity"]
    section_order = list(dict.fromkeys(str(block["sectionKind"]) for block in remaining))
    for section_kind in section_order:
        lines.extend((f"## {SECTION_LABELS.get(section_kind, '其他经历')}", ""))
        for block in remaining:
            if block["sectionKind"] != section_kind:
                continue
            title = str(block["title"])
            if title and title != SECTION_LABELS.get(section_kind):
                lines.extend((f"### {title}", ""))
            lines.extend((str(block["text"]), ""))
    return "\n".join(lines).strip() + "\n"


class ResumeDocumentExportService:
    """Export approved revisions beneath one project-local output root."""

    def __init__(
        self,
        *,
        project_root: Path | None = None,
        formal_export_validator: Callable[[ResumeRevision], ResumeRevision] | None = None,
        template_registry: ResumeTemplateRegistry | None = None,
    ) -> None:
        self.project_root = (project_root or _project_root()).resolve()
        self.output_root = (self.project_root / "outputs" / "resumes").resolve()
        self.artifact_root = (self.output_root / "_artifacts").resolve()
        self.formal_export_validator = formal_export_validator
        self.template_registry = template_registry or ResumeTemplateRegistry()
        try:
            self.output_root.relative_to(self.project_root)
            self.artifact_root.relative_to(self.output_root)
        except ValueError as exc:
            raise ValueError("项目outputs/resumes通过链接越界，已拒绝启用导出") from exc

    def _content_addressed_artifact(
        self,
        *,
        payload: bytes,
        digest: str,
        suffix: str,
    ) -> Path:
        self.artifact_root.mkdir(parents=True, exist_ok=True)
        resolved_root = self.artifact_root.resolve()
        try:
            resolved_root.relative_to(self.output_root)
        except ValueError as exc:
            raise ValueError("简历内容寻址存储通过链接越界") from exc
        target = (resolved_root / f"{digest}{suffix}").resolve()
        try:
            target.relative_to(resolved_root)
        except ValueError as exc:
            raise ValueError("简历内容寻址产物路径越界") from exc
        if target.exists():
            existing_digest = sha256(target.read_bytes()).hexdigest()
            if existing_digest != digest:
                raise RuntimeError("简历内容寻址产物哈希冲突")
            return target
        self._atomic_write_bytes(target, payload)
        return target

    def _target_directory(self, relative_directory: str | Path) -> Path:
        relative = Path(relative_directory)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("简历导出目录必须位于项目outputs/resumes内")
        target = (self.output_root / relative).resolve()
        try:
            target.relative_to(self.output_root)
        except ValueError as exc:
            raise ValueError("简历导出目录越界，已拒绝写入") from exc
        target.mkdir(parents=True, exist_ok=True)
        # Resolve again after creation so a pre-existing link cannot redirect writes.
        resolved = target.resolve()
        try:
            resolved.relative_to(self.output_root)
        except ValueError as exc:
            raise ValueError("简历导出目录通过链接越界，已拒绝写入") from exc
        return resolved

    @staticmethod
    def _atomic_write_bytes(target: Path, payload: bytes) -> None:
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            with temporary.open("xb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()

    @staticmethod
    def _atomic_generate(target: Path, writer: Callable[[Path], None]) -> None:
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            writer(temporary)
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise RuntimeError("简历导出没有生成有效文件")
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()

    @staticmethod
    def _require_available(targets: Iterable[Path], *, overwrite: bool) -> None:
        if overwrite:
            return
        existing = [path.name for path in targets if path.exists()]
        if existing:
            raise FileExistsError("简历导出文件已存在：" + "、".join(existing))

    @staticmethod
    def _write_docx(path: Path, plan: ResumeRenderPlan, review_copy: bool) -> None:
        try:
            from docx import Document
            from docx.enum.section import WD_SECTION
            from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
            from docx.oxml.ns import qn
            from docx.shared import Mm, Pt, RGBColor
        except ImportError as exc:
            raise RuntimeError(
                "缺少DOCX导出依赖python-docx，请安装desktop文档导出依赖后重试"
            ) from exc

        document = Document()
        section = document.sections[0]
        section.start_type = WD_SECTION.NEW_PAGE
        section.page_width = Mm(210)
        section.page_height = Mm(297)
        top, right, bottom, left = plan.template.page_margin_mm
        section.top_margin = Mm(top)
        section.right_margin = Mm(right)
        section.bottom_margin = Mm(bottom)
        section.left_margin = Mm(left)
        document.core_properties.title = plan.target_job_title or "简历"
        document.core_properties.subject = plan.template.display_name

        tokens = plan.style_tokens
        theme = RGBColor.from_string(str(tokens["themeColor"]).lstrip("#").upper())
        base_space = float(tokens["paragraphSpaceAfterPt"])
        body_leading = plan.font_size_pt * float(tokens["bodyLineHeight"])

        def style_run(run: object, *, size: float, bold: bool = False) -> None:
            run.font.name = "Microsoft YaHei"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
            run.font.size = Pt(size)
            run.font.bold = bold

        normal = document.styles["Normal"]
        normal.font.name = "Microsoft YaHei"
        normal._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
        normal.font.size = Pt(plan.font_size_pt)
        normal.paragraph_format.space_after = Pt(base_space)
        normal.paragraph_format.line_spacing = Pt(body_leading)
        normal.paragraph_format.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
        normal.paragraph_format.widow_control = True

        def add_text(
            text: str,
            *,
            size: float | None = None,
            bold: bool = False,
            color: bool = False,
            centered: bool = False,
            keep_with_next: bool = False,
            keep_together: bool = True,
            space_before_pt: float = 0,
            space_after_pt: float | None = None,
        ) -> object:
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.space_before = Pt(space_before_pt)
            paragraph.paragraph_format.space_after = Pt(
                base_space if space_after_pt is None else space_after_pt
            )
            paragraph.paragraph_format.keep_together = keep_together
            paragraph.paragraph_format.keep_with_next = keep_with_next
            paragraph.paragraph_format.widow_control = True
            if centered:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run(text)
            style_run(run, size=size or plan.font_size_pt, bold=bold)
            if color:
                run.font.color.rgb = theme
            return paragraph

        if review_copy:
            add_text(
                "待事实核对的简历预览，不可直接用于投递。",
                bold=True,
                color=True,
            )
        blocks = list(plan.blocks)
        identity = [block for block in blocks if block["sectionKind"] == "identity"]
        if identity:
            add_text(
                str(identity[0]["text"]),
                size=float(tokens["titleFontSizePt"]),
                bold=True,
                color=True,
                centered=True,
                keep_with_next=True,
            )
            for block in identity[1:]:
                add_text(str(block["text"]), centered=True)
        if plan.target_job_title:
            target = f"目标岗位：{plan.target_job_title}"
            if plan.target_company:
                target += f"｜{plan.target_company}"
            add_text(target, bold=True, centered=True)
        remaining = [block for block in blocks if block["sectionKind"] != "identity"]
        section_order = list(
            dict.fromkeys(str(block["sectionKind"]) for block in remaining)
        )
        for section_kind in section_order:
            add_text(
                SECTION_LABELS.get(section_kind, "其他经历"),
                size=float(tokens["sectionHeadingFontSizePt"]),
                bold=True,
                color=True,
                keep_with_next=True,
                space_before_pt=float(tokens["sectionSpaceBeforePt"]),
                space_after_pt=2,
            )
            for block in remaining:
                if block["sectionKind"] != section_kind:
                    continue
                title = str(block["title"])
                if title and title != SECTION_LABELS.get(section_kind):
                    add_text(
                        title,
                        bold=True,
                        keep_with_next=True,
                        space_after_pt=1,
                    )
                add_text(
                    str(block["text"]),
                    keep_together=False,
                    space_after_pt=base_space,
                )
        document.save(path)
        # DOCX is a ZIP archive.  python-docx otherwise stamps every member with
        # the wall-clock time, which makes byte hashes differ across identical
        # formal-export retries.  Repacking with a fixed timestamp preserves the
        # Office package while making content-addressed storage reproducible.
        source = BytesIO(path.read_bytes())
        normalized = BytesIO()
        with ZipFile(source, "r") as archive, ZipFile(
            normalized,
            "w",
            compression=ZIP_DEFLATED,
        ) as target:
            for member in archive.infolist():
                info = ZipInfo(member.filename, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = ZIP_DEFLATED
                info.external_attr = member.external_attr
                info.create_system = member.create_system
                target.writestr(info, archive.read(member.filename))
        path.write_bytes(normalized.getvalue())

        verification = Document(path)
        verification_section = verification.sections[0]
        if (
            abs(float(verification_section.page_width.mm) - 210) > 0.2
            or abs(float(verification_section.page_height.mm) - 297) > 0.2
        ):
            raise RuntimeError("DOCX导出A4页面校验失败")
        extracted = _normalized_readback(
            "\n".join(paragraph.text for paragraph in verification.paragraphs)
        )
        missing = [
            str(block["blockId"])
            for block in blocks
            if _normalized_readback(str(block["text"])) not in extracted
        ]
        if missing:
            raise RuntimeError("DOCX导出回读校验失败，缺少内容块：" + "、".join(missing))

    @staticmethod
    def _write_pdf(path: Path, plan: ResumeRenderPlan, review_copy: bool) -> None:
        try:
            from reportlab.lib.enums import TA_CENTER
            from reportlab.lib.colors import HexColor
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
            from reportlab.lib.units import mm
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.cidfonts import UnicodeCIDFont
            from reportlab.pdfbase.ttfonts import TTFont
            from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
        except ImportError as exc:
            raise RuntimeError(
                "缺少PDF导出依赖reportlab，请安装desktop文档导出依赖后重试"
            ) from exc
        regular_font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
        bold_font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyhbd.ttc"
        if regular_font.is_file():
            font_name = "ResumeCJK"
            bold_font_name = "ResumeCJKBold"
            try:
                pdfmetrics.getFont(font_name)
            except KeyError:
                pdfmetrics.registerFont(TTFont(font_name, str(regular_font)))
            try:
                pdfmetrics.getFont(bold_font_name)
            except KeyError:
                pdfmetrics.registerFont(
                    TTFont(
                        bold_font_name,
                        str(bold_font if bold_font.is_file() else regular_font),
                    )
                )
        else:
            font_name = "STSong-Light"
            bold_font_name = font_name
            try:
                pdfmetrics.getFont(font_name)
            except KeyError:
                pdfmetrics.registerFont(UnicodeCIDFont(font_name))
        styles = getSampleStyleSheet()
        tokens = plan.style_tokens
        body_leading = plan.font_size_pt * float(tokens["bodyLineHeight"])
        theme_color = HexColor(str(tokens["themeColor"]))
        title_style = ParagraphStyle(
            "resume_title",
            parent=styles["Title"],
            fontName=bold_font_name,
            fontSize=float(tokens["titleFontSizePt"]),
            alignment=TA_CENTER,
            leading=plan.font_size_pt + 9,
            textColor=theme_color,
            keepWithNext=True,
            spaceAfter=5,
            wordWrap="CJK",
        )
        heading_style = ParagraphStyle(
            "resume_heading",
            parent=styles["Heading2"],
            fontName=bold_font_name,
            fontSize=float(tokens["sectionHeadingFontSizePt"]),
            leading=plan.font_size_pt + 5,
            textColor=theme_color,
            spaceBefore=float(tokens["sectionSpaceBeforePt"]),
            spaceAfter=2,
            keepWithNext=True,
            wordWrap="CJK",
        )
        subheading_style = ParagraphStyle(
            "resume_subheading",
            parent=styles["BodyText"],
            fontName=bold_font_name,
            fontSize=plan.font_size_pt,
            leading=body_leading,
            spaceAfter=1,
            keepWithNext=True,
            wordWrap="CJK",
        )
        body_style = ParagraphStyle(
            "resume_body",
            parent=styles["BodyText"],
            fontName=font_name,
            fontSize=plan.font_size_pt,
            leading=body_leading,
            spaceAfter=float(tokens["paragraphSpaceAfterPt"]),
            allowWidows=0,
            allowOrphans=0,
            wordWrap="CJK",
        )
        story: list[object] = []
        if review_copy:
            story.extend(
                (
                    Paragraph("待事实核对的简历预览，不可直接用于投递。", body_style),
                    Spacer(1, 4 * mm),
                )
            )
        blocks = list(plan.blocks)
        identity = [block for block in blocks if block["sectionKind"] == "identity"]
        if identity:
            story.append(Paragraph(escape(str(identity[0]["text"])), title_style))
            for block in identity[1:]:
                story.append(Paragraph(escape(str(block["text"])), body_style))
        if plan.target_job_title:
            target = f"目标岗位：{plan.target_job_title}"
            if plan.target_company:
                target += f"｜{plan.target_company}"
            story.append(Paragraph(escape(target), body_style))
        remaining = [block for block in blocks if block["sectionKind"] != "identity"]
        section_order = list(
            dict.fromkeys(str(block["sectionKind"]) for block in remaining)
        )
        for section_kind in section_order:
            story.append(
                Paragraph(
                    escape(SECTION_LABELS.get(section_kind, "其他经历")),
                    heading_style,
                )
            )
            for block in remaining:
                if block["sectionKind"] != section_kind:
                    continue
                title = str(block["title"])
                block_story: list[object] = []
                if title and title != SECTION_LABELS.get(section_kind):
                    block_story.append(Paragraph(escape(title), subheading_style))
                block_story.append(
                    Paragraph(
                        escape(str(block["text"])).replace("\n", "<br/>"),
                        body_style,
                    )
                )
                # ``KeepTogether([heading, body])`` can be repositioned by
                # ReportLab with a negative frame offset when the pair lands
                # exactly at an A4 page boundary (observed as clipped Chinese
                # text at the top-left of the following page).  The heading's
                # own ``keepWithNext`` contract already prevents an orphaned
                # title while leaving the body safely splittable.
                story.extend(block_story)
        top, right, bottom, left = plan.template.page_margin_mm
        document = SimpleDocTemplate(
            str(path),
            pagesize=A4,
            invariant=1,
            pageCompression=1,
            leftMargin=left * mm,
            rightMargin=right * mm,
            topMargin=top * mm,
            bottomMargin=bottom * mm,
            title=plan.target_job_title or "简历",
            author="Candidate Career Agent",
            allowSplitting=1,
        )
        document.build(story)
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("缺少PDF回读校验依赖pypdf") from exc
        reader = PdfReader(str(path))
        extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
        if not extracted.strip():
            raise RuntimeError("PDF导出回读校验失败：没有可选择的文字")
        normalized = _normalized_readback(extracted)
        missing = [
            str(block["blockId"])
            for block in blocks
            if _normalized_readback(str(block["text"])) not in normalized
        ]
        if missing:
            raise RuntimeError("PDF导出回读校验失败，缺少内容块：" + "、".join(missing))
        for page in reader.pages:
            width = float(page.mediabox.width)
            height = float(page.mediabox.height)
            if abs(width - 595.2756) > 1 or abs(height - 841.8898) > 1:
                raise RuntimeError("PDF导出A4页面校验失败")

    def export_revision(
        self,
        revision: ResumeRevision,
        *,
        formats: Iterable[str] = ("markdown", "docx", "pdf"),
        relative_directory: str | Path = "",
        file_stem: str = "",
        review_copy: bool = False,
        overwrite: bool = False,
        appearance: ResumeAppearanceSettings | None = None,
    ) -> dict[str, object]:
        revision.validate()
        normalized_formats = list(
            dict.fromkeys(str(value).strip().casefold() for value in formats)
        )
        if not normalized_formats or any(
            value not in SUPPORTED_EXPORT_FORMATS for value in normalized_formats
        ):
            raise ValueError("简历导出格式仅支持markdown、docx和pdf")
        if revision.status != "approved" and not review_copy:
            raise ValueError("未批准简历只能导出带标识的核对预览")
        if not review_copy:
            if self.formal_export_validator is None:
                raise ValueError("正式简历导出缺少当前事实与岗位绑定校验")
            revision = self.formal_export_validator(revision)
            revision.validate()
            if revision.status != "approved":
                raise ValueError("正式简历导出只能使用仍然有效的批准修订")
        target_directory = self._target_directory(relative_directory)
        default_stem = "_".join(
            value
            for value in (
                revision.content.target_company,
                revision.content.target_job_title,
                f"v{revision.version}",
            )
            if value.strip()
        )
        stem = _safe_name(file_stem or default_stem or f"resume_v{revision.version}")
        suffixes = {"markdown": ".md", "docx": ".docx", "pdf": ".pdf"}
        targets = {
            format_name: target_directory / f"{stem}{suffixes[format_name]}"
            for format_name in normalized_formats
        }
        manifest_target = target_directory / f"{stem}_export_manifest.json"
        self._require_available([*targets.values(), manifest_target], overwrite=overwrite)
        render_plan = self.template_registry.build_render_plan(
            revision.content,
            appearance,
        )
        markdown = render_resume_plan_markdown(render_plan, review_copy=review_copy)
        produced: dict[str, dict[str, object]] = {}
        for format_name, target in targets.items():
            if format_name == "markdown":
                self._atomic_write_bytes(target, markdown.encode("utf-8"))
            elif format_name == "docx":
                self._atomic_generate(
                    target,
                    lambda path: self._write_docx(path, render_plan, review_copy),
                )
            else:
                self._atomic_generate(
                    target,
                    lambda path: self._write_pdf(path, render_plan, review_copy),
                )
            payload = target.read_bytes()
            digest = sha256(payload).hexdigest()
            managed_artifact = self._content_addressed_artifact(
                payload=payload,
                digest=digest,
                suffix=target.suffix.casefold(),
            )
            if format_name == "markdown":
                readback_text = target.read_text(encoding="utf-8")
                page_count = 1
            elif format_name == "docx":
                from docx import Document

                readback_text = "\n".join(
                    paragraph.text for paragraph in Document(target).paragraphs
                )
                page_count = 0
            else:
                from pypdf import PdfReader

                reader = PdfReader(str(target))
                readback_text = "\n".join(
                    page.extract_text() or "" for page in reader.pages
                )
                page_count = len(reader.pages)
            produced[format_name] = {
                "path": str(target),
                "managedArtifactPath": str(managed_artifact),
                "bytes": len(payload),
                "sha256": digest,
                "pageCount": page_count,
                "readbackTextSha256": sha256(
                    _normalized_readback(readback_text).encode("utf-8")
                ).hexdigest(),
            }
        manifest = {
            "revisionId": revision.revision_id,
            "resumeId": revision.resume_id,
            "version": revision.version,
            "contentHash": revision.content_hash,
            "status": revision.status,
            "reviewCopy": review_copy,
            "templateId": render_plan.template.template_id,
            "presentationMode": render_plan.presentation_mode,
            "renderFingerprint": render_plan.render_fingerprint,
            "appearance": {
                "fontSizePt": render_plan.font_size_pt,
                "density": render_plan.density,
                "themeColor": render_plan.theme_color,
                "sectionOrder": list(render_plan.section_order),
            },
            "orderedBlockIds": [
                str(block["blockId"]) for block in render_plan.blocks
            ],
            "factRefs": list(render_plan.fact_refs),
            "files": produced,
        }
        self._atomic_write_bytes(
            manifest_target,
            json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        return {**manifest, "manifestPath": str(manifest_target)}
