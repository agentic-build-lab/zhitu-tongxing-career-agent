from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_store import CareerRepository


class _CandidateModel:
    def __init__(self) -> None:
        self.generate_call_count = 0

    @staticmethod
    def selected_reasoner() -> dict[str, str]:
        return {"provider": "deepseek", "model": "candidate-test-model"}

    def generate_structured(
        self,
        _system_prompt: str,
        payload: dict[str, object],
    ) -> dict[str, object]:
        self.generate_call_count += 1
        context = payload["context"]
        assert isinstance(context, dict)
        segments = context["segments"]
        assert isinstance(segments, list) and segments
        segment = segments[0]
        assert isinstance(segment, dict)
        return {
            "records": [
                {
                    "evidenceType": "project",
                    "title": "本地资料生命周期",
                    "objective": "验证资料分析与事实复核边界",
                    "responsibilities": ["实现可审计资料链路"],
                    "technicalStack": ["Python"],
                    "challenges": ["事实边界"],
                    "actions": ["增加本人确认门"],
                    "verifiableResults": [],
                    "retrospective": "保持来源可追溯",
                    "claims": [
                        {
                            "claimType": "experience",
                            "statement": "实现了本地资料生命周期与事实复核链路",
                            "canonicalName": "资料生命周期",
                            "skills": ["Python"],
                            "tags": ["AI Agent"],
                            "metrics": [],
                            "useScopes": ["analysis"],
                            "sourceAnchors": [
                                {
                                    "segmentId": segment["segmentId"],
                                    "excerpt": "实现了本地资料生命周期与事实复核链路",
                                }
                            ],
                        }
                    ],
                }
            ]
        }


def _static_root(tmp_path: Path) -> Path:
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate document lifecycle</main>",
        encoding="utf-8",
    )
    return static_root


def _security_headers(root: str) -> dict[str, str]:
    request = Request(f"{root}/api/session", headers={"Origin": root})
    with urlopen(request, timeout=10) as response:
        payload = json.load(response)
        cookie = response.headers["Set-Cookie"].split(";", 1)[0]
    return {
        "Cookie": cookie,
        "Origin": root,
        "X-CSRF-Token": str(payload["csrfToken"]),
    }


def _post_json(
    root: str,
    path: str,
    payload: dict[str, object],
    security_headers: dict[str, str],
) -> dict[str, object]:
    request = Request(
        f"{root}{path}",
        method="POST",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **security_headers},
    )
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"POST {path} failed with {exc.code}: {detail}"
        ) from exc


def _import_document(
    root: str,
    security_headers: dict[str, str],
    *,
    filename: str,
    text: str,
) -> dict[str, object]:
    request = Request(
        f"{root}/api/documents/import",
        method="POST",
        data=text.encode("utf-8"),
        headers={
            "Content-Type": "application/octet-stream",
            "X-File-Name": quote(filename),
            **security_headers,
        },
    )
    with urlopen(request, timeout=15) as response:
        return json.load(response)


def _load_json(root: str, path: str) -> dict[str, object]:
    with urlopen(f"{root}{path}", timeout=10) as response:
        return json.load(response)


def _repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(display_name="Candidate"))
    return repository


def test_remove_hides_and_revokes_while_restore_does_not_reauthorize(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    with CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        security = _security_headers(root)
        imported = _import_document(
            root,
            security,
            filename="candidate.md",
            text="实现了本地资料生命周期与事实复核链路。",
        )
        document = imported["document"]
        assert isinstance(document, dict)
        document_id = str(document["document_id"])
        _post_json(
            root,
            f"/api/documents/{quote(document_id)}/access",
            {"granted": True},
            security,
        )

        lifecycle = _load_json(root, "/api/documents/lifecycle-workspace")["data"]
        assert isinstance(lifecycle, dict)
        policy = lifecycle["retentionPolicy"]
        updated_policy = _post_json(
            root,
            "/api/documents/retention-policy",
            {
                "expectedVersion": policy["version"],
                "removedDocumentRetentionDays": 45,
                "backupRetentionDays": 21,
                "minimalAuditRetentionDays": 120,
                "impactReportTtlDays": 5,
            },
            security,
        )
        assert updated_policy["data"]["version"] == 2
        assert updated_policy["data"]["retentionIsFinite"] is True
        assert updated_policy["documentWorkspace"]["retentionPolicy"][
            "backupRetentionDays"
        ] == 21
        lifecycle = updated_policy["documentWorkspace"]
        items = lifecycle["documents"]
        assert isinstance(items, list)
        state = items[0]["lifecycle"]
        assert isinstance(state, dict)
        removed = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/remove",
            {"expectedVersion": state["version"]},
            security,
        )

        assert removed["data"]["status"] == "removed"
        assert removed["workspace"]["candidateDocuments"] == []
        removed_item = removed["documentWorkspace"]["documents"][0]
        assert removed_item["document"]["codex_access_granted"] is False
        assert removed_item["lifecycle"]["status"] == "removed"

        restored = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/restore",
            {"expectedVersion": removed["data"]["version"]},
            security,
        )
        assert restored["data"]["status"] == "active"
        assert restored["data"]["codexAccessGranted"] is False
        assert restored["workspace"]["candidateDocuments"][0][
            "codex_access_granted"
        ] is False
        assert "source_path" not in json.dumps(restored, ensure_ascii=False)


def test_purge_preview_cancel_and_execute_clear_managed_source(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    with CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        security = _security_headers(root)
        imported = _import_document(
            root,
            security,
            filename="purge-me.txt",
            text="仅用于验证永久删除影响报告。",
        )
        document = imported["document"]
        assert isinstance(document, dict)
        document_id = str(document["document_id"])
        lifecycle = _load_json(root, "/api/documents/lifecycle-workspace")["data"]
        version = lifecycle["documents"][0]["lifecycle"]["version"]
        removed = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/remove",
            {"expectedVersion": version},
            security,
        )
        preview = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/purge-preview",
            {"expectedVersion": removed["data"]["version"]},
            security,
        )
        report = preview["data"]
        assert report["status"] == "preview"
        assert report["clearedBySystem"]
        assert report["retainedUntil"]
        assert report["userActionRequired"]
        assert preview["documentWorkspace"]["summary"]["pendingPurgeCount"] == 1
        loaded_report = _load_json(
            root,
            f"/api/documents/purge-reports/{quote(report['reportId'])}",
        )["data"]
        assert loaded_report["reportFingerprint"] == report["reportFingerprint"]

        cancelled = _post_json(
            root,
            f"/api/documents/purge-reports/{quote(report['reportId'])}/cancel",
            {"expectedLifecycleVersion": report["lifecycleVersion"]},
            security,
        )
        assert cancelled["data"]["cancelled"] is True
        assert cancelled["data"]["state"]["status"] == "removed"

        preview_again = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/purge-preview",
            {
                "expectedVersion": cancelled["data"]["state"]["version"],
            },
            security,
        )
        report_again = preview_again["data"]
        executed = _post_json(
            root,
            (
                "/api/documents/purge-reports/"
                f"{quote(report_again['reportId'])}/execute"
            ),
            {
                "expectedLifecycleVersion": report_again["lifecycleVersion"],
                "confirmedFactAction": "not_applicable",
                "artifactActions": {},
            },
            security,
        )
        assert executed["data"]["purged"] is True
        assert executed["documentWorkspace"]["summary"]["documentCount"] == 0
        assert executed["workspace"]["candidateDocuments"] == []
        managed_sources = list(
            (tmp_path / "candidate_source_files").rglob("purge-me.txt")
        )
        assert managed_sources == []
        assert "source_path" not in json.dumps(executed, ensure_ascii=False)

        replay = _post_json(
            root,
            (
                "/api/documents/purge-reports/"
                f"{quote(report_again['reportId'])}/execute"
            ),
            {
                "expectedLifecycleVersion": report_again["lifecycleVersion"],
                "confirmedFactAction": "not_applicable",
                "artifactActions": {},
            },
            security,
        )
        assert replay["data"]["purged"] is True
        assert replay["data"]["idempotentReplay"] is True


def test_web_analysis_reuses_fingerprint_cache_and_returns_usage_projection(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    model = _CandidateModel()
    with CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
        model_service=model,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        security = _security_headers(root)
        imported = _import_document(
            root,
            security,
            filename="analysis.md",
            text="实现了本地资料生命周期与事实复核链路。",
        )
        document = imported["document"]
        assert isinstance(document, dict)
        document_id = str(document["document_id"])
        _post_json(
            root,
            f"/api/documents/{quote(document_id)}/access",
            {"granted": True},
            security,
        )
        workspace = _load_json(root, "/api/documents/lifecycle-workspace")["data"]
        version = workspace["documents"][0]["lifecycle"]["version"]

        first = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/analyze",
            {"expectedVersion": version, "forceRefresh": False},
            security,
        )
        replay = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/analyze",
            {"expectedVersion": version, "forceRefresh": False},
            security,
        )

        assert model.generate_call_count == 1
        assert first["data"]["modelCallPerformed"] is True
        assert replay["data"]["cacheHit"] is True
        assert replay["data"]["modelCallPerformed"] is False
        projection = replay["data"]["analysisProjection"]
        assert projection["analysis"]["usedSegments"]
        assert projection["analysis"]["returnedCharacters"] > 0
        assert projection["analysis"]["estimatedTokens"] > 0
        assert projection["analysis"]["tokenCountIsEstimated"] is True
        assert projection["analysis"]["estimatedTokensSaved"] > 0
        assert projection["review"]["confirmationRequired"] is True
        assert projection["externalCallsPerformed"] is False
        assert "source_path" not in json.dumps(replay, ensure_ascii=False)
