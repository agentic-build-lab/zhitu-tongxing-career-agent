from __future__ import annotations

import inspect
from queue import Queue

import pytest

from desktop_reply_agent.document_workspace_tab import (
    DOCUMENT_KIND_LABELS,
    DocumentOwnerSelection,
    DocumentWorkspaceTab,
    document_workspace_action_state,
    format_document_summary,
    format_segment_locator,
    resolve_document_owner,
)
from desktop_reply_agent.offer_models import OfferVersion, OfferVersionStatus
from desktop_reply_agent.source_document_models import SourceDocument


class _FakeVariable:
    def __init__(self, value: str) -> None:
        self.value = value

    def get(self) -> str:
        return self.value


def _document(
    *,
    document_kind: str = "candidate",
    extraction_status: str = "extracted",
    granted: bool = False,
) -> SourceDocument:
    requires_ocr = extraction_status == "ocr_required"
    return SourceDocument(
        document_id="source_document_demo",
        document_kind=document_kind,
        owner_type=(
            "candidate_profile"
            if document_kind == "candidate"
            else "offer_version" if document_kind == "offer" else "none"
        ),
        owner_id=(
            "primary"
            if document_kind == "candidate"
            else "offer_version_demo" if document_kind == "offer" else ""
        ),
        display_name="candidate_profile.txt",
        file_suffix=".pdf" if requires_ocr else ".txt",
        source_path=r"C:\private\candidate_profile.txt",
        file_sha256="a" * 64,
        text_sha256="" if requires_ocr else "b" * 64,
        byte_size=100,
        extracted_characters=0 if requires_ocr else 20,
        segment_count=0 if requires_ocr else 2,
        extraction_method="pypdf_text" if requires_ocr else "utf8_text",
        extractor_version="source_document_extractor_v1",
        extraction_status=extraction_status,
        warnings=(
            ["PDF 未包含可提取文字，需要人工选择 OCR；系统不会下载模型。"]
            if requires_ocr
            else []
        ),
        codex_access_granted=granted,
    )


def test_constructor_keeps_repository_and_optional_model_boundaries() -> None:
    assert list(inspect.signature(DocumentWorkspaceTab).parameters) == [
        "parent",
        "repository",
        "model_service",
        "on_analyze_document",
        "on_analysis_complete",
    ]


def test_three_categories_use_explicit_chinese_labels() -> None:
    assert DOCUMENT_KIND_LABELS == {
        "候选人资料": "candidate",
        "Offer 文件": "offer",
        "通用资料": "generic",
    }


def test_owner_resolution_is_deterministic_for_candidate_and_generic() -> None:
    assert resolve_document_owner("候选人资料") == DocumentOwnerSelection(
        document_kind="candidate",
        owner_type="candidate_profile",
        owner_id="primary",
    )
    assert resolve_document_owner("通用资料") == DocumentOwnerSelection(
        document_kind="generic",
        owner_type="none",
        owner_id="",
    )


def test_offer_owner_requires_an_existing_draft_version() -> None:
    assert resolve_document_owner(
        "Offer 文件",
        offer_version_id="offer_version_1",
        offer_version_status="draft",
    ) == DocumentOwnerSelection(
        document_kind="offer",
        owner_type="offer_version",
        owner_id="offer_version_1",
    )
    with pytest.raises(ValueError, match="必须选择"):
        resolve_document_owner("Offer 文件")
    with pytest.raises(ValueError, match="只能归属"):
        resolve_document_owner(
            "Offer 文件",
            offer_version_id="offer_version_1",
            offer_version_status="user_confirmed",
        )


def test_current_owner_checks_repository_existence_before_import() -> None:
    draft = OfferVersion(
        offer_version_id="offer_version_draft",
        offer_id="offer_demo",
        version=1,
        status=OfferVersionStatus.DRAFT,
    )

    class _OfferRepository:
        @staticmethod
        def get_version(version_id: str):
            return draft if version_id == draft.offer_version_id else None

    tab = DocumentWorkspaceTab.__new__(DocumentWorkspaceTab)
    tab.kind_variable = _FakeVariable("Offer 文件")
    tab.offer_version_variable = _FakeVariable("offer_version_draft")
    tab.offer_repository = _OfferRepository()

    assert tab._current_owner().owner_id == "offer_version_draft"
    tab.offer_version_variable = _FakeVariable("missing")
    with pytest.raises(ValueError, match="不存在"):
        tab._current_owner()


@pytest.mark.parametrize(
    ("locator", "expected"),
    [
        ({"kind": "pdf_page", "page": 3}, "PDF 第 3 页"),
        ({"kind": "docx_paragraph", "paragraph": 8}, "Word 第 8 段"),
        (
            {"kind": "docx_table_row", "table": 2, "row": 4},
            "Word 第 2 张表第 4 行",
        ),
        (
            {"kind": "text_lines", "line_start": 5, "line_end": 9},
            "文本 第 5-9 行",
        ),
        ({"kind": "json_pointer", "pointer": "/project"}, "JSON 节点 /project"),
    ],
)
def test_structured_locator_has_readable_chinese_summary(locator, expected) -> None:
    assert format_segment_locator(locator) == expected


def test_document_summary_is_path_free_and_explains_authorization() -> None:
    document = _document(granted=False)

    summary = format_document_summary(document)

    assert "未授权智能分析" in summary
    assert "完整本地路径不会出现在 Codex" in summary
    assert document.source_path not in summary


def test_action_state_separates_grant_revoke_preview_and_analysis() -> None:
    ungranted = document_workspace_action_state(_document(granted=False))
    assert ungranted == {
        "preview": True,
        "grant_codex": True,
        "revoke_codex": False,
        "analyze": False,
        "requires_ocr": False,
        "reason": "请先明确授权智能分析读取脱敏片段",
    }

    granted = document_workspace_action_state(_document(granted=True))
    assert granted["grant_codex"] is False
    assert granted["revoke_codex"] is True

    busy = document_workspace_action_state(
        _document(granted=True),
        analysis_in_progress=True,
    )
    assert busy["analyze"] is False
    assert "进行中" in str(busy["reason"])


def test_scanned_pdf_is_prominently_blocked_until_ocr() -> None:
    document = _document(extraction_status="ocr_required")

    state = document_workspace_action_state(document)
    summary = format_document_summary(document)

    assert state["preview"] is False
    assert state["analyze"] is False
    assert state["requires_ocr"] is True
    assert "不会自动下载模型" in str(state["reason"])
    assert "扫描件提示" in summary


def test_generic_document_is_previewable_but_not_domain_analyzable() -> None:
    state = document_workspace_action_state(_document(document_kind="generic"))

    assert state["preview"] is True
    assert state["analyze"] is False
    assert "通用资料" in str(state["reason"])


def test_analysis_worker_only_places_result_on_queue() -> None:
    tab = DocumentWorkspaceTab.__new__(DocumentWorkspaceTab)
    tab.on_analyze_document = lambda document_id, kind: {
        "documentId": document_id,
        "kind": kind,
    }
    tab._analysis_queue = Queue()

    tab._analysis_worker("document_1", "candidate")

    assert tab._analysis_queue.get_nowait() == (
        "success",
        {"documentId": "document_1", "kind": "candidate"},
    )


def test_analysis_worker_captures_errors_without_touching_tk() -> None:
    tab = DocumentWorkspaceTab.__new__(DocumentWorkspaceTab)

    def fail(_document_id: str, _kind: str):
        raise RuntimeError("分析失败")

    tab.on_analyze_document = fail
    tab._analysis_queue = Queue()

    tab._analysis_worker("document_1", "offer")

    status, error = tab._analysis_queue.get_nowait()
    assert status == "error"
    assert isinstance(error, RuntimeError)
    assert str(error) == "分析失败"
