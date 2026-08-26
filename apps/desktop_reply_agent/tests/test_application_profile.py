from __future__ import annotations

import json

import pytest

from desktop_reply_agent.application_profile import (
    APPLICATION_PROFILE_CONTRACT,
    APPLICATION_PROFILE_EXPORT_FORMAT,
    OPENJOB_AUTOFILL_EXPORT_FORMAT,
    CandidateApplicationProfileService,
)
from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_store import CareerRepository


def service(tmp_path) -> tuple[CareerRepository, CandidateApplicationProfileService]:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            profile_id="primary",
            target_roles=["AI 应用工程师"],
            preferred_cities=["北京市"],
        )
    )
    return repository, CandidateApplicationProfileService(repository)


def open_job_backup(name: str = "仅用于本地测试的姓名") -> dict[str, object]:
    return {
        "format": "OpenJobAutofillProfileBackup",
        "version": 1,
        "profileV2": {
            "schemaVersion": 2,
            "sections": {
                "basic": {
                    "key": "basic",
                    "kind": "simple",
                    "values": {
                        "姓名": name,
                        "电话": "13800000000",
                        "邮箱": "local@example.com",
                        "现居城市": "北京市",
                        "证件号码": "LOCAL-TEST-ID",
                    },
                },
                "education": {
                    "key": "education",
                    "kind": "repeat",
                    "items": [
                        {
                            "values": {
                                "学校": "示例大学",
                                "学历": "硕士研究生",
                                "专业": "计算机科学",
                                "结束时间": "2027-06",
                            }
                        }
                    ],
                },
                "computer": {
                    "key": "computer",
                    "kind": "simple",
                    "values": {"专业技能": "Python、FastAPI、React"},
                },
                "project": {
                    "key": "project",
                    "kind": "repeat",
                    "items": [{"values": {"项目经历": "本地网申助手"}}],
                },
            },
        },
    }


def test_import_is_draft_and_workspace_never_exposes_values(tmp_path) -> None:
    _repository, application_profile = service(tmp_path)
    source = tmp_path / "profile.json"
    source.write_text(
        json.dumps(open_job_backup(), ensure_ascii=False),
        encoding="utf-8",
    )

    workspace = application_profile.create_import_draft(source)

    assert workspace["contractVersion"] == APPLICATION_PROFILE_CONTRACT
    assert workspace["pendingImport"]["valuesIncluded"] is False
    assert "姓名" in workspace["pendingImport"]["detectedLabels"]
    serialized = json.dumps(workspace, ensure_ascii=False)
    assert "仅用于本地测试的姓名" not in serialized
    assert "13800000000" not in serialized
    assert "LOCAL-TEST-ID" not in serialized
    assert workspace["privacy"] == {
        "storage": "local_only",
        "actualValuesIncludedInWorkspace": False,
        "candidateNameDisplayed": False,
    }
    assert workspace["safety"]["finalSubmitEnabled"] is False


def test_confirmed_import_saves_missing_facts_and_attachment(tmp_path) -> None:
    repository, application_profile = service(tmp_path)
    source = tmp_path / "profile.json"
    source.write_text(
        json.dumps(open_job_backup(), ensure_ascii=False),
        encoding="utf-8",
    )
    draft = application_profile.create_import_draft(source)["pendingImport"]

    with pytest.raises(PermissionError):
        application_profile.apply_import(draft["draftId"], confirmed=False)

    workspace = application_profile.apply_import(draft["draftId"], confirmed=True)

    profile = repository.load_profile()
    assert profile.display_name == "仅用于本地测试的姓名"
    assert profile.phone == "13800000000"
    assert profile.email == "local@example.com"
    assert profile.target_roles == ["AI 应用工程师"]
    assert profile.preferred_cities == ["北京市"]
    assert workspace["pendingImport"] is None
    assert workspace["attachmentCount"] == 1
    assert workspace["version"] == 1
    assert workspace["completionPercent"] >= 80
    assert "仅用于本地测试的姓名" not in json.dumps(workspace, ensure_ascii=False)


def test_confirmed_import_does_not_overwrite_existing_facts_or_preferences(tmp_path) -> None:
    repository, application_profile = service(tmp_path)
    current = repository.load_profile()
    current.display_name = "已有本机姓名"
    current.phone = "13900000000"
    repository.save_profile(current)
    source = tmp_path / "profile.json"
    source.write_text(
        json.dumps(open_job_backup("新导入姓名"), ensure_ascii=False),
        encoding="utf-8",
    )

    draft_id = application_profile.create_import_draft(source)["pendingImport"]["draftId"]
    application_profile.apply_import(draft_id, confirmed=True)

    profile = repository.load_profile()
    assert profile.display_name == "已有本机姓名"
    assert profile.phone == "13900000000"
    assert profile.email == "local@example.com"
    assert profile.target_roles == ["AI 应用工程师"]
    assert profile.preferred_cities == ["北京市"]


def test_mapping_preview_returns_sources_without_values_and_gates_high_risk(tmp_path) -> None:
    _repository, application_profile = service(tmp_path)
    source = tmp_path / "profile.json"
    source.write_text(
        json.dumps(open_job_backup(), ensure_ascii=False),
        encoding="utf-8",
    )
    draft_id = application_profile.create_import_draft(source)["pendingImport"]["draftId"]
    application_profile.apply_import(draft_id, confirmed=True)

    preview = application_profile.mapping_preview(
        [
            {"fieldId": "email", "label": "Email", "required": True},
            {"fieldId": "id", "label": "身份证号码", "required": True},
            {"fieldId": "unknown", "label": "是否愿意参加开放日", "required": True},
        ]
    )

    by_id = {item["fieldId"]: item for item in preview["fields"]}
    assert by_id["email"]["action"] == "auto_fill"
    assert by_id["email"]["sourceLabel"] == "邮箱"
    assert by_id["id"]["action"] == "review_required"
    assert by_id["id"]["highRisk"] is True
    assert by_id["unknown"]["action"] == "missing_required"
    assert preview["actualValuesIncluded"] is False
    assert "local@example.com" not in json.dumps(preview, ensure_ascii=False)
    assert "LOCAL-TEST-ID" not in json.dumps(preview, ensure_ascii=False)


def test_extension_export_is_local_profile_contract_and_has_no_file_path(tmp_path) -> None:
    _repository, application_profile = service(tmp_path)
    source = tmp_path / "profile.json"
    source.write_text(
        json.dumps(open_job_backup(), ensure_ascii=False),
        encoding="utf-8",
    )
    draft_id = application_profile.create_import_draft(source)["pendingImport"]["draftId"]
    application_profile.apply_import(draft_id, confirmed=True)

    exported = application_profile.extension_export()

    assert exported["format"] == APPLICATION_PROFILE_EXPORT_FORMAT
    assert exported["sections"]["basic"]["items"][0]["values"]["姓名"]
    assert exported["attachments"][0]["pathIncluded"] is False
    assert str(tmp_path) not in json.dumps(exported, ensure_ascii=False)
    assert exported["safety"]["finalSubmitEnabled"] is False

    written = application_profile.write_extension_export()
    target = application_profile.database_path.parent / "exports" / "job_application_autofill" / written["filename"]
    assert target.is_file()
    assert written["localPath"] == str(target.resolve())
    assert written["actualValuesIncludedInResponse"] is False
    assert written["candidateNameDisplayed"] is False
    assert "仅用于本地测试的姓名" not in json.dumps(written, ensure_ascii=False)


def test_openjobautofill_export_matches_pinned_oss_backup_contract(tmp_path) -> None:
    _repository, application_profile = service(tmp_path)
    source = tmp_path / "profile.json"
    source.write_text(
        json.dumps(open_job_backup(), ensure_ascii=False),
        encoding="utf-8",
    )
    draft_id = application_profile.create_import_draft(source)["pendingImport"]["draftId"]
    application_profile.apply_import(draft_id, confirmed=True)

    exported = application_profile.openjobautofill_export()

    assert exported["format"] == OPENJOB_AUTOFILL_EXPORT_FORMAT
    assert exported["version"] == 1
    assert exported["profileV2"]["schemaVersion"] == 2
    assert exported["profileV2"]["sections"]["basic"]["kind"] == "simple"
    assert exported["profileV2"]["sections"]["basic"]["values"]["姓名"]
    assert exported["profileV2"]["sections"]["education"]["kind"] == "repeat"
    assert exported["profileV2"]["sections"]["education"]["items"]

    export_directory = application_profile.database_path.parent / "exports" / "job_application_autofill"
    export_directory.mkdir(parents=True, exist_ok=True)
    legacy_target = export_directory / "openjobautofill-profile.json"
    legacy_target.write_text("legacy", encoding="utf-8")
    written = application_profile.write_openjobautofill_export()
    target = application_profile.database_path.parent / "exports" / "job_application_autofill" / written["filename"]
    assert target.is_file()
    assert target.name == "网申助手资料.json"
    assert not legacy_target.exists()
    assert json.loads(target.read_text(encoding="utf-8"))["format"] == OPENJOB_AUTOFILL_EXPORT_FORMAT
    assert written["upstream"]["license"] == "MIT"
    assert written["actualValuesIncludedInResponse"] is False
    assert "仅用于本地测试的姓名" not in json.dumps(written, ensure_ascii=False)
