from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from threading import Event

import pytest

from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.document_context_projection import (
    DocumentContextProjectionService,
    MAX_CONTEXT_CHARACTERS,
)
from desktop_reply_agent.source_document_ingestion import SourceDocumentIngestionService
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


def _workspace(tmp_path: Path):
    career = CareerRepository(tmp_path / "career.sqlite3")
    repository = SourceDocumentRepository(career)
    return (
        repository,
        SourceDocumentIngestionService(repository),
        DocumentContextProjectionService(repository),
    )


def _import_text(
    tmp_path: Path,
    text: str,
    *,
    granted: bool,
    owner_id: str = "offer_version_1",
):
    repository, ingestion, projection = _workspace(tmp_path)
    path = tmp_path / "private_offer.txt"
    path.write_text(text, encoding="utf-8")
    imported = ingestion.import_document(
        path,
        document_kind="offer",
        owner_type="offer_version",
        owner_id=owner_id,
        codex_access_granted=granted,
    )
    return repository, projection, imported, path


def test_context_requires_explicit_user_authorization(tmp_path: Path) -> None:
    repository, projection, imported, _ = _import_text(
        tmp_path,
        "月薪 25000 元",
        granted=False,
    )

    with pytest.raises(PermissionError, match="明确授权"):
        projection.get_manifest(imported.document.document_id)
    with pytest.raises(PermissionError, match="明确授权"):
        projection.get_context(imported.document.document_id)

    repository.set_codex_access(imported.document.document_id, True, actor="user")
    assert projection.get_manifest(imported.document.document_id)["notModified"] is False

    with pytest.raises(ValueError, match="只有用户"):
        repository.set_codex_access(
            imported.document.document_id,
            False,
            actor="codex",
        )


def test_unauthorized_context_never_reads_document_segments(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, projection, imported, _ = _import_text(
        tmp_path,
        "这段正文不能在未授权时被读取",
        granted=False,
    )
    segment_read_attempted = False

    def fail_if_segments_are_read(*_args: object) -> list[object]:
        nonlocal segment_read_attempted
        segment_read_attempted = True
        raise AssertionError("未授权请求不应读取正文片段")

    monkeypatch.setattr(projection, "_read_segments", fail_if_segments_are_read)

    with pytest.raises(PermissionError, match="明确授权"):
        projection.get_context(imported.document.document_id)

    assert segment_read_attempted is False


def test_context_uses_one_snapshot_across_concurrent_revocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository, projection, imported, _ = _import_text(
        tmp_path,
        "授权快照中的原始正文",
        granted=True,
    )
    document_id = imported.document.document_id
    original_read_segments = projection._read_segments
    authorization_was_read = Event()
    continue_segment_read = Event()
    revoke_write_applied = Event()

    def pause_before_segment_read(
        connection: sqlite3.Connection,
        requested_document_id: str,
    ):
        authorization_was_read.set()
        assert continue_segment_read.wait(5), "等待并发撤权超时"
        return original_read_segments(connection, requested_document_id)

    monkeypatch.setattr(projection, "_read_segments", pause_before_segment_read)

    replacement_text = "撤权事务写入的新正文"
    replacement_hash = sha256(replacement_text.encode("utf-8")).hexdigest()

    def revoke_and_replace_text() -> None:
        connection = sqlite3.connect(repository.path, timeout=5.0)
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE source_documents
                SET codex_access_granted = 0
                WHERE document_id = ?
                """,
                (document_id,),
            )
            connection.execute(
                """
                UPDATE source_document_segments
                SET text = ?, text_sha256 = ?, character_count = ?, token_estimate = ?
                WHERE document_id = ?
                """,
                (
                    replacement_text,
                    replacement_hash,
                    len(replacement_text),
                    len(replacement_text),
                    document_id,
                ),
            )
            revoke_write_applied.set()
            connection.commit()
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        context_future = executor.submit(projection.get_context, document_id)
        assert authorization_was_read.wait(5), "授权读取未进入测试屏障"
        revoke_future = executor.submit(revoke_and_replace_text)
        assert revoke_write_applied.wait(5), "撤权写入未进入测试屏障"
        continue_segment_read.set()
        context = context_future.result(timeout=5)
        revoke_future.result(timeout=5)

    rendered = json.dumps(context, ensure_ascii=False)
    assert "授权快照中的原始正文" in rendered
    assert replacement_text not in rendered

    with pytest.raises(PermissionError):
        projection.get_context(document_id)


def test_manifest_and_context_never_expose_absolute_source_path(tmp_path: Path) -> None:
    _, projection, imported, path = _import_text(
        tmp_path,
        "月薪 25000 元\n\n工作地点 北京",
        granted=True,
    )

    manifest = projection.get_manifest(imported.document.document_id)
    context = projection.get_context(imported.document.document_id)
    serialized = json.dumps({"manifest": manifest, "context": context}, ensure_ascii=False)

    assert "source_path" not in serialized
    assert str(path.resolve()) not in serialized
    assert manifest["document"]["displayName"] == path.name


def test_local_keyword_selection_returns_only_relevant_segments(tmp_path: Path) -> None:
    _, projection, imported, _ = _import_text(
        tmp_path,
        "团队活动是每周读书会\n\n基础月薪 25000 元，按月发放\n\n办公地点在北京",
        granted=True,
    )

    context = projection.get_context(
        imported.document.document_id,
        term_codes=["base_salary_amount_minor", "base_salary_period"],
        max_chars=1_000,
    )

    assert context["selectedSegmentCount"] == 1
    assert "25000" in context["segments"][0]["text"]
    assert "读书会" not in json.dumps(context, ensure_ascii=False)
    assert context["segments"][0]["relevanceScore"] > 0


def test_keyword_zero_match_falls_back_to_original_document_order(
    tmp_path: Path,
) -> None:
    _, projection, imported, _ = _import_text(
        tmp_path,
        "Built event-driven workflows with Python, FastAPI, and Playwright.",
        granted=True,
    )

    context = projection.get_context(
        imported.document.document_id,
        query="薪资福利",
        max_chars=1_000,
    )

    assert context["keywordFallbackApplied"] is True
    assert context["selectedSegmentCount"] == 1
    assert context["segments"][0]["ordinal"] == 1
    assert context["segments"][0]["relevanceScore"] == 0
    assert "event-driven workflows" in context["segments"][0]["text"]


def test_projection_redacts_private_values_before_returning_context(tmp_path: Path) -> None:
    _, projection, imported, _ = _import_text(
        tmp_path,
        "联系人 13812345678，邮箱 user@example.com，月薪 25000 元",
        granted=True,
    )

    context = projection.get_context(imported.document.document_id)
    rendered = json.dumps(context, ensure_ascii=False)

    assert context["redactionApplied"] is True
    assert "13812345678" not in rendered
    assert "user@example.com" not in rendered
    assert "25000" in rendered


def test_projection_redacts_email_adjacent_to_chinese_text(tmp_path: Path) -> None:
    _, projection, imported, _ = _import_text(
        tmp_path,
        "邮箱candidate@example.com，项目经历可另行核验",
        granted=True,
    )

    context = projection.get_context(imported.document.document_id)
    rendered = json.dumps(context, ensure_ascii=False)

    assert "candidate@example.com" not in rendered
    assert "[邮箱已隐藏]" in rendered


@pytest.mark.parametrize(
    "source",
    [
        '"api_key": "abcd1234"',
        "api_key: 'abcd1234'",
        "password abcd1234",
        "access_token = token1234",
    ],
)
def test_projection_redacts_quoted_and_spaced_secrets(
    tmp_path: Path,
    source: str,
) -> None:
    _, projection, imported, _ = _import_text(tmp_path, source, granted=True)

    context = projection.get_context(imported.document.document_id)
    rendered = json.dumps(context, ensure_ascii=False)

    assert "abcd1234" not in rendered
    assert "token1234" not in rendered
    assert "[敏感值已隐藏]" in rendered


def test_projection_redacts_labeled_candidate_name(tmp_path: Path) -> None:
    _, projection, imported, _ = _import_text(
        tmp_path,
        "姓名：张三\n手机号：13812345678\n项目：职业代理",
        granted=True,
    )

    context = projection.get_context(imported.document.document_id)
    rendered = json.dumps(context, ensure_ascii=False)

    assert "张三" not in rendered
    assert "13812345678" not in rendered
    assert "[姓名已隐藏]" in rendered


def test_max_chars_is_a_hard_limit_and_marks_partial_segment(tmp_path: Path) -> None:
    _, projection, imported, _ = _import_text(
        tmp_path,
        "薪资条款：" + "高" * 500,
        granted=True,
    )

    context = projection.get_context(
        imported.document.document_id,
        query="薪资",
        max_chars=25,
    )

    assert context["returnedCharacters"] == 25
    assert len(context["segments"][0]["text"]) == 25
    assert context["segments"][0]["truncated"] is True

    with pytest.raises(ValueError, match="1 到 40000"):
        projection.get_context(imported.document.document_id, max_chars=0)
    with pytest.raises(ValueError, match="1 到 40000"):
        projection.get_context(
            imported.document.document_id,
            max_chars=MAX_CONTEXT_CHARACTERS + 1,
        )


def test_context_fingerprint_supports_not_modified_without_repeating_text(
    tmp_path: Path,
) -> None:
    _, projection, imported, _ = _import_text(
        tmp_path,
        "基础月薪 25000 元\n\n试用期三个月",
        granted=True,
    )
    first = projection.get_context(
        imported.document.document_id,
        term_codes=["base_salary_amount_minor"],
        max_chars=2_000,
    )

    cached = projection.get_context(
        imported.document.document_id,
        term_codes=["base_salary_amount_minor"],
        max_chars=2_000,
        if_none_match=first["fingerprint"],
    )

    assert cached == {
        "documentId": imported.document.document_id,
        "fingerprint": first["fingerprint"],
        "notModified": True,
    }
    assert "segments" not in cached

    changed_query = projection.get_context(
        imported.document.document_id,
        term_codes=["probation_duration"],
        max_chars=2_000,
        if_none_match=first["fingerprint"],
    )
    assert changed_query["notModified"] is False
    assert changed_query["fingerprint"] != first["fingerprint"]


def test_revoked_access_blocks_even_a_known_fingerprint(tmp_path: Path) -> None:
    repository, projection, imported, _ = _import_text(
        tmp_path,
        "月薪 25000 元",
        granted=True,
    )
    first = projection.get_context(imported.document.document_id)
    repository.set_codex_access(imported.document.document_id, False, actor="user")

    with pytest.raises(PermissionError):
        projection.get_context(
            imported.document.document_id,
            if_none_match=first["fingerprint"],
        )


def test_locator_projection_drops_path_like_fields(tmp_path: Path) -> None:
    repository, projection, imported, path = _import_text(
        tmp_path,
        "基础月薪 25000 元",
        granted=True,
    )
    segment_id = imported.segments[0].segment_id
    with sqlite3.connect(repository.path) as connection:
        connection.execute(
            "UPDATE source_document_segments SET locator_json = ? WHERE segment_id = ?",
            (
                json.dumps(
                    {
                        "kind": "text_lines",
                        "line_start": 1,
                        "source_path": str(path.resolve()),
                    }
                ),
                segment_id,
            ),
        )

    context = projection.get_context(imported.document.document_id)

    assert context["segments"][0]["locator"] == {
        "kind": "text_lines",
        "line_start": 1,
    }
    assert str(path.resolve()) not in json.dumps(context, ensure_ascii=False)


def test_list_authorized_documents_is_owner_scoped(tmp_path: Path) -> None:
    repository, ingestion, projection = _workspace(tmp_path)
    first_path = tmp_path / "first.txt"
    second_path = tmp_path / "second.txt"
    first_path.write_text("第一份", encoding="utf-8")
    second_path.write_text("第二份", encoding="utf-8")
    ingestion.import_document(
        first_path,
        document_kind="offer",
        owner_type="offer_version",
        owner_id="version_a",
        codex_access_granted=True,
    )
    ingestion.import_document(
        second_path,
        document_kind="offer",
        owner_type="offer_version",
        owner_id="version_b",
        codex_access_granted=True,
    )

    listed = projection.list_authorized_documents(
        owner_type="offer_version",
        owner_id="version_a",
    )

    assert len(listed) == 1
    assert listed[0]["ownerId"] == "version_a"
    assert "source_path" not in listed[0]


def test_unknown_term_code_and_invalid_cache_fingerprint_are_rejected(
    tmp_path: Path,
) -> None:
    _, projection, imported, _ = _import_text(
        tmp_path,
        "薪资 25000 元",
        granted=True,
    )
    with pytest.raises(ValueError, match="不支持"):
        projection.get_context(
            imported.document.document_id,
            term_codes=["invented_term"],
        )
    with pytest.raises(ValueError, match="64 位"):
        projection.get_context(
            imported.document.document_id,
            if_none_match="bad",
        )
