from __future__ import annotations

import json
from urllib.parse import quote
from urllib.request import Request, urlopen

from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_store import CareerRepository


def security(root: str) -> dict[str, str]:
    with urlopen(
        Request(f"{root}/api/session", headers={"Origin": root}),
        timeout=5,
    ) as response:
        payload = json.load(response)
        cookie = response.headers["Set-Cookie"].split(";", 1)[0]
    return {
        "Origin": root,
        "Cookie": cookie,
        "X-CSRF-Token": payload["csrfToken"],
    }


def profile_document() -> bytes:
    return json.dumps(
        {
            "format": "OpenJobAutofillProfileBackup",
            "profileV2": {
                "sections": {
                    "basic": {
                        "values": {
                            "姓名": "不得出现在工作台的测试姓名",
                            "电话": "13800000000",
                            "邮箱": "candidate@example.com",
                            "现居城市": "济南市",
                        }
                    },
                    "education": {
                        "items": [
                            {
                                "values": {
                                    "学历": "本科",
                                    "专业": "软件工程",
                                }
                            }
                        ]
                    },
                    "computer": {"values": {"专业技能": "Python、React"}},
                    "project": {"items": [{"values": {"项目经历": "本地项目"}}]},
                }
            },
        },
        ensure_ascii=False,
    ).encode("utf-8")


def test_application_profile_http_import_review_apply_export_and_mapping(tmp_path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(target_roles=["AI 工程师"]))
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text("<main/>", encoding="utf-8")

    with CandidateWebServer(repository, static_root=static_root, port=0) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        headers = security(root)
        content = profile_document()
        import_request = Request(
            f"{root}/api/application-profile/import",
            method="POST",
            data=content,
            headers={
                **headers,
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("本机网申资料.json"),
            },
        )
        with urlopen(import_request, timeout=5) as response:
            imported = json.load(response)["data"]
        draft_id = imported["pendingImport"]["draftId"]
        assert "不得出现在工作台的测试姓名" not in json.dumps(imported, ensure_ascii=False)

        apply_request = Request(
            f"{root}/api/application-profile/imports/{quote(draft_id)}/apply",
            method="POST",
            data=b'{"confirmed":true}',
            headers={**headers, "Content-Type": "application/json"},
        )
        with urlopen(apply_request, timeout=5) as response:
            applied = json.load(response)["data"]

        mapping_request = Request(
            f"{root}/api/application-profile/mapping-preview",
            method="POST",
            data=json.dumps(
                {
                    "formFields": [
                        {"fieldId": "email", "label": "电子邮箱", "required": True},
                        {"fieldId": "declaration", "label": "本人声明", "required": True},
                    ]
                }
            ).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
        )
        with urlopen(mapping_request, timeout=5) as response:
            mapping = json.load(response)["data"]

        export_request = Request(
            f"{root}/api/application-profile/extension-export",
            headers=headers,
        )
        with urlopen(export_request, timeout=5) as response:
            exported = json.load(response)["data"]

        local_export_request = Request(
            f"{root}/api/application-profile/extension-export-local",
            method="POST",
            data=b'{"confirmed":true}',
            headers={**headers, "Content-Type": "application/json"},
        )
        with urlopen(local_export_request, timeout=5) as response:
            local_export = json.load(response)["data"]

        open_source_export_request = Request(
            f"{root}/api/application-profile/openjobautofill-export-local",
            method="POST",
            data=b'{"confirmed":true}',
            headers={**headers, "Content-Type": "application/json"},
        )
        with urlopen(open_source_export_request, timeout=5) as response:
            open_source_export = json.load(response)["data"]

    assert applied["pendingImport"] is None
    assert applied["privacy"]["candidateNameDisplayed"] is False
    assert applied["safety"]["externalWritePerformed"] is False
    assert applied["safety"]["finalSubmitEnabled"] is False
    assert mapping["fields"][0]["action"] == "auto_fill"
    assert mapping["fields"][1]["action"] == "missing_required"
    assert mapping["actualValuesIncluded"] is False
    assert exported["format"] == "CandidateLocalApplicationProfile"
    assert exported["sections"]["basic"]["items"][0]["values"]["姓名"] == "不得出现在工作台的测试姓名"
    assert all(item["pathIncluded"] is False for item in exported["attachments"])
    assert local_export["actualValuesIncludedInResponse"] is False
    assert local_export["candidateNameDisplayed"] is False
    assert "不得出现在工作台的测试姓名" not in json.dumps(local_export, ensure_ascii=False)
    assert local_export["localPath"].endswith("candidate-application-profile.json")
    assert open_source_export["format"] == "OpenJobAutofillProfileBackup"
    assert open_source_export["upstream"]["license"] == "MIT"
    assert open_source_export["actualValuesIncludedInResponse"] is False
    assert "不得出现在工作台的测试姓名" not in json.dumps(open_source_export, ensure_ascii=False)
    assert open_source_export["localPath"].endswith("网申助手资料.json")
