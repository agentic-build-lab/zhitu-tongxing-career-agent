from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any
from urllib.parse import quote

from .resume_presentation_workflow import ResumePresentationWorkflowService
from .resume_product_models import ResumePresentationSettings


RESUME_PRESENTATION_APPROVAL_CONFIRMATION = "确认批准当前简历版式"
RESUME_FORMAL_EXPORT_CONFIRMATION = "确认生成正式简历文件"
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")


def _strict_payload(
    payload: object,
    *,
    allowed: set[str],
    required: set[str],
    label: str,
) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError(f"{label}必须是对象")
    unknown = set(payload) - allowed
    missing = required - set(payload)
    if unknown:
        raise ValueError(f"{label}包含未知字段：{'、'.join(sorted(unknown))}")
    if missing:
        raise ValueError(f"{label}缺少字段：{'、'.join(sorted(missing))}")
    if any(not isinstance(key, str) for key in payload):
        raise ValueError(f"{label}字段名必须是字符串")
    return payload


def _identifier(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是字符串")
    normalized = value.strip()
    if not _IDENTIFIER_PATTERN.fullmatch(normalized):
        raise ValueError(f"{label}无效")
    return normalized


def _positive_revision(value: object, label: str) -> int:
    if type(value) is not int or value < 1:
        raise ValueError(f"{label}必须是大于等于1的整数")
    return value


def _sha256(value: object, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError(f"{label}必须是小写SHA-256")
    return value


class CandidateResumePresentationWebService:
    """Strict candidate-Web facade for local presentation approval and export."""

    def __init__(self, workflow: ResumePresentationWorkflowService) -> None:
        self.workflow = workflow

    @staticmethod
    def parse_settings(payload: object) -> ResumePresentationSettings:
        if not isinstance(payload, Mapping):
            raise ValueError("简历展示设置必须是对象")
        return ResumePresentationSettings.from_dict(payload)

    @staticmethod
    def _decorate_workspace(workspace: Mapping[str, Any]) -> dict[str, Any]:
        return {
            **dict(workspace),
            "contractVersion": "candidate_resume_presentation_web_v1",
            "approvalConfirmation": RESUME_PRESENTATION_APPROVAL_CONFIRMATION,
            "formalExportConfirmation": RESUME_FORMAL_EXPORT_CONFIRMATION,
            "approvalConsequence": {
                "bindsExactRenderFingerprint": True,
                "createsExternalApplicationOrMessage": False,
            },
            "formalExportConsequence": {
                "writesOnlyProjectLocalFiles": True,
                "createsExternalApplicationOrMessage": False,
            },
            "externalWritePerformed": False,
        }

    def workspace(self, resume_revision_id: object, mode: object) -> dict[str, Any]:
        revision_id = _identifier(resume_revision_id, "简历修订标识")
        if not isinstance(mode, str) or mode not in {"ats", "human_reading"}:
            raise ValueError("简历展示模式必须是ats或human_reading")
        return self._decorate_workspace(
            self.workflow.workspace(
                resume_revision_id=revision_id,
                mode=mode,
            )
        )

    def create(self, resume_revision_id: object, payload: object) -> dict[str, Any]:
        values = _strict_payload(
            payload,
            allowed={"settings"},
            required={"settings"},
            label="新建简历展示请求",
        )
        revision_id = _identifier(resume_revision_id, "简历修订标识")
        settings = self.parse_settings(values["settings"])
        presentation = self.workflow.create(
            resume_revision_id=revision_id,
            settings=settings,
        )
        return self.workspace(revision_id, presentation.settings.mode)

    def save(self, presentation_id: object, payload: object) -> dict[str, Any]:
        values = _strict_payload(
            payload,
            allowed={"expectedRevision", "settings"},
            required={"expectedRevision", "settings"},
            label="保存简历展示请求",
        )
        identifier = _identifier(presentation_id, "简历展示标识")
        settings = self.parse_settings(values["settings"])
        presentation = self.workflow.save(
            identifier,
            settings=settings,
            expected_revision=_positive_revision(
                values["expectedRevision"], "预期简历展示修订号"
            ),
        )
        return self.workspace(
            presentation.resume_revision_id,
            presentation.settings.mode,
        )

    def approve(self, presentation_id: object, payload: object) -> dict[str, Any]:
        values = _strict_payload(
            payload,
            allowed={
                "expectedRevision",
                "expectedRenderFingerprint",
                "confirmation",
            },
            required={
                "expectedRevision",
                "expectedRenderFingerprint",
                "confirmation",
            },
            label="批准简历展示请求",
        )
        if values["confirmation"] != RESUME_PRESENTATION_APPROVAL_CONFIRMATION:
            raise PermissionError("必须明确确认批准当前简历版式")
        identifier = _identifier(presentation_id, "简历展示标识")
        presentation = self.workflow.approve(
            identifier,
            expected_revision=_positive_revision(
                values["expectedRevision"], "预期简历展示修订号"
            ),
            expected_render_fingerprint=_sha256(
                values["expectedRenderFingerprint"], "预期渲染指纹"
            ),
        )
        return self.workspace(
            presentation.resume_revision_id,
            presentation.settings.mode,
        )

    def export(self, presentation_id: object, payload: object) -> dict[str, Any]:
        values = _strict_payload(
            payload,
            allowed={
                "expectedRevision",
                "expectedRenderFingerprint",
                "formats",
                "confirmation",
            },
            required={
                "expectedRevision",
                "expectedRenderFingerprint",
                "formats",
                "confirmation",
            },
            label="正式简历导出请求",
        )
        if values["confirmation"] != RESUME_FORMAL_EXPORT_CONFIRMATION:
            raise PermissionError("必须明确确认生成正式简历文件")
        formats = values["formats"]
        if (
            not isinstance(formats, list)
            or not formats
            or len(formats) > 2
            or any(not isinstance(value, str) for value in formats)
            or len(set(formats)) != len(formats)
            or not set(formats) <= {"docx", "pdf"}
        ):
            raise ValueError("正式简历格式必须是无重复的docx/pdf列表")
        result = self.workflow.export_formal(
            _identifier(presentation_id, "简历展示标识"),
            expected_presentation_revision=_positive_revision(
                values["expectedRevision"], "预期简历展示修订号"
            ),
            expected_render_fingerprint=_sha256(
                values["expectedRenderFingerprint"], "预期渲染指纹"
            ),
            formats=formats,
        )
        files = {
            format_name: {
                **dict(details),
                "downloadUrl": (
                    "/api/resume-render-artifacts/"
                    f"{quote(str(details['artifactId']), safe='')}/download"
                ),
            }
            for format_name, details in dict(result["files"]).items()
        }
        # The workflow already exposes a path-free, credential-free projection.
        return {
            **result,
            "files": files,
            "contractVersion": "candidate_resume_formal_export_web_v1",
            "externalWritePerformed": False,
        }
