from __future__ import annotations

import json
from pathlib import Path
import socket
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.source_document_ingestion import MAX_DOCUMENT_BYTES
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


def _static_root(tmp_path: Path) -> Path:
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate evidence workspace</main>",
        encoding="utf-8",
    )
    return static_root


def _workspace(host: str, port: int) -> dict[str, object]:
    with urlopen(f"http://{host}:{port}/api/workspace", timeout=10) as response:
        return json.load(response)


def _candidate_security_headers(host: str, port: int) -> dict[str, str]:
    origin = f"http://{host}:{port}"
    request = Request(
        f"{origin}/api/session",
        headers={"Origin": origin},
    )
    with urlopen(request, timeout=10) as response:
        payload = json.load(response)
        cookie = response.headers["Set-Cookie"].split(";", 1)[0]
    return {
        "Cookie": cookie,
        "Origin": origin,
        "X-CSRF-Token": str(payload["csrfToken"]),
    }


def _post_json(
    host: str,
    port: int,
    path: str,
    payload: dict[str, object],
) -> dict[str, object]:
    request = Request(
        f"http://{host}:{port}{path}",
        method="POST",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            **_candidate_security_headers(host, port),
        },
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def _post_document(
    host: str,
    port: int,
    *,
    filename: str,
    content: bytes,
) -> dict[str, object]:
    request = Request(
        f"http://{host}:{port}/api/documents/import",
        method="POST",
        data=content,
        headers={
            "Content-Type": "application/octet-stream",
            "X-File-Name": quote(filename),
            **_candidate_security_headers(host, port),
        },
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def _evidence_item(
    workspace: dict[str, object],
    evidence_id: str,
) -> dict[str, object]:
    items = workspace["candidateEvidence"]
    assert isinstance(items, list)
    return next(
        item
        for item in items
        if isinstance(item, dict)
        and isinstance(item.get("record"), dict)
        and item["record"].get("evidence_id") == evidence_id
    )


def test_candidate_document_import_is_private_until_user_grants_access(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="Visible Candidate",
            email="demo@example.com",
            phone="13800000000",
        )
    )
    document_repository = SourceDocumentRepository(repository)

    with CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
    ) as server:
        host, port = server.address
        _post_document(
            host,
            port,
            filename="candidate_publication.md",
            content=(
                "# Publication\n\n"
                "Built and evaluated a robust control-system prototype."
            ).encode("utf-8"),
        )
        workspace = _workspace(host, port)
        documents = workspace["candidateDocuments"]
        assert isinstance(documents, list)
        assert len(documents) == 1
        document = documents[0]
        assert isinstance(document, dict)
        document_id = str(document["document_id"])

        private_document = document_repository.get_document(document_id)
        assert private_document is not None
        private_source_path = private_document.source_path
        serialized_workspace = json.dumps(workspace, ensure_ascii=False)

        assert document["document_kind"] == "candidate"
        assert document["owner_type"] == "candidate_profile"
        assert document["owner_id"] == "primary"
        assert document["codex_access_granted"] is False
        assert len(str(document["content_fingerprint"])) == 64
        assert "source_path" not in document
        assert private_source_path not in serialized_workspace
        assert "demo@example.com" not in serialized_workspace
        assert "13800000000" not in serialized_workspace

        _post_json(
            host,
            port,
            f"/api/documents/{quote(document_id)}/access",
            {"granted": True},
        )
        granted = _workspace(host, port)["candidateDocuments"][0]
        assert granted["codex_access_granted"] is True
        assert "source_path" not in granted

        _post_json(
            host,
            port,
            f"/api/documents/{quote(document_id)}/access",
            {"granted": False},
        )
        revoked = _workspace(host, port)["candidateDocuments"][0]
        assert revoked["codex_access_granted"] is False
        assert "source_path" not in revoked

        unsupported_request = Request(
            f"http://{host}:{port}/api/documents/import",
            method="POST",
            data=b"MZ",
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("candidate.exe"),
                **_candidate_security_headers(host, port),
            },
        )
        with pytest.raises(HTTPError) as unsupported_error:
            urlopen(unsupported_request, timeout=10)

        # Send headers only: the server must reject from Content-Length before
        # reading or buffering any oversized request body.
        raw_security_headers = _candidate_security_headers(host, port)
        with socket.create_connection((host, port), timeout=10) as connection:
            connection.sendall(
                (
                    "POST /api/documents/import HTTP/1.0\r\n"
                    f"Host: {host}:{port}\r\n"
                    f"Origin: {raw_security_headers['Origin']}\r\n"
                    f"Cookie: {raw_security_headers['Cookie']}\r\n"
                    "X-CSRF-Token: "
                    f"{raw_security_headers['X-CSRF-Token']}\r\n"
                    "Content-Type: application/octet-stream\r\n"
                    f"Content-Length: {MAX_DOCUMENT_BYTES + 1}\r\n"
                    "X-File-Name: oversized.md\r\n"
                    "\r\n"
                ).encode("ascii")
            )
            oversized_response = connection.recv(4096)

        assert unsupported_error.value.code in {400, 413, 415}
        assert b" 413 " in oversized_response.split(b"\r\n", 1)[0]
        assert len(_workspace(host, port)["candidateDocuments"]) == 1

    with pytest.raises(ValueError, match="Codex|user|鐢ㄦ埛"):
        document_repository.set_codex_access(
            document_id,
            True,
            actor="codex",
        )


def test_candidate_evidence_web_edit_stays_draft_and_confirmation_is_scoped(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    evidence_service = CandidateEvidenceService(repository)
    private_source_reference = "local:C:/private/paper.pdf"
    draft = evidence_service.create_draft(
        evidence_type="publication",
        title="Robust control publication",
        objective="Study robust control under uncertain operating conditions.",
        source_references=[private_source_reference],
        source_kind="document_import",
        claims=[
            {
                "claim_type": "achievement",
                "statement": "Contributed materially to the published research.",
                "skills": ["Robust control"],
                "source_reference": private_source_reference,
                "use_scopes": ["analysis"],
            }
        ],
    )
    evidence_id = str(draft["record"]["evidence_id"])
    claim_id = str(draft["claims"][0]["claim_id"])

    with CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
    ) as server:
        host, port = server.address
        initial_workspace = _workspace(host, port)
        initial = _evidence_item(initial_workspace, evidence_id)

        assert initial["record"]["status"] == "draft"
        assert initial["record"]["evidence_id"] == evidence_id
        assert "C:/private" not in json.dumps(
            initial_workspace,
            ensure_ascii=False,
        )
        stored = evidence_service.get(evidence_id)
        assert stored["record"]["source_references"] == [
            private_source_reference
        ]
        assert stored["claims"][0]["source_reference"] == (
            private_source_reference
        )
        projected_source_references = initial["record"]["source_references"]
        projected_claim_source = initial["claims"][0]["source_reference"]
        assert private_source_reference not in projected_source_references
        assert projected_claim_source != private_source_reference
        for purpose in ("analysis", "resume", "recruiter_chat", "interview"):
            assert evidence_service.confirmed_snapshot(purpose=purpose)[
                "claimCount"
            ] == 0

        _post_json(
            host,
            port,
            f"/api/evidence/{quote(evidence_id)}/draft",
            {
                "expectedVersion": 1,
                "title": "Robust control publication - reviewed",
                # The browser edits the redacted projection. Saving it must
                # not replace the private raw references in the repository.
                "sourceReferences": projected_source_references,
                "claims": [
                    {
                        "claimId": claim_id,
                        "claimType": "achievement",
                        "statement": (
                            "Contributed materially to the published research "
                            "and can explain its technical approach."
                        ),
                        "skills": ["Robust control"],
                        "sourceRef": projected_claim_source,
                        "useScopes": ["resume"],
                    }
                ],
            },
        )
        edited_workspace = _workspace(host, port)
        edited = _evidence_item(edited_workspace, evidence_id)

        assert edited["record"]["status"] == "draft"
        assert edited["record"]["version"] == 2
        assert edited["record"]["title"] == (
            "Robust control publication - reviewed"
        )
        assert edited["claims"][0]["status"] == "draft"
        assert edited["claims"][0]["use_scopes"] == ["analysis", "resume"]
        assert "C:/private" not in json.dumps(
            edited_workspace,
            ensure_ascii=False,
        )
        stored_after_round_trip = evidence_service.get(evidence_id)
        assert stored_after_round_trip["record"]["source_references"] == [
            private_source_reference
        ]
        assert stored_after_round_trip["claims"][0]["source_reference"] == (
            private_source_reference
        )
        assert evidence_service.confirmed_snapshot(purpose="resume")[
            "claimCount"
        ] == 0

        stale_request = Request(
            f"http://{host}:{port}/api/evidence/{quote(evidence_id)}/draft",
            method="POST",
            data=json.dumps(
                {
                    "expectedVersion": 1,
                    "title": "A stale edit must not win",
                }
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                **_candidate_security_headers(host, port),
            },
        )
        with pytest.raises(HTTPError) as stale_error:
            urlopen(stale_request, timeout=10)
        assert stale_error.value.code == 409
        assert _evidence_item(_workspace(host, port), evidence_id)["record"][
            "title"
        ] == "Robust control publication - reviewed"

        _post_json(
            host,
            port,
            f"/api/evidence/{quote(evidence_id)}/confirm",
            {"expectedVersion": 2},
        )
        confirmed = _evidence_item(_workspace(host, port), evidence_id)

        assert confirmed["record"]["status"] == "user_confirmed"
        assert confirmed["claims"][0]["status"] == "user_confirmed"
        assert evidence_service.confirmed_snapshot(purpose="analysis")[
            "claimCount"
        ] == 1
        assert evidence_service.confirmed_snapshot(purpose="resume")[
            "claimCount"
        ] == 1
        assert evidence_service.confirmed_snapshot(purpose="recruiter_chat")[
            "claimCount"
        ] == 0
        assert evidence_service.confirmed_snapshot(purpose="interview")[
            "claimCount"
        ] == 0


def test_candidate_evidence_rejection_requires_a_user_reason(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    evidence_service = CandidateEvidenceService(repository)
    draft = evidence_service.create_draft(
        evidence_type="project",
        title="Unverified project claim",
        objective="Keep unverified claims out of candidate-facing outputs.",
        claims=[
            {
                "claim_type": "experience",
                "statement": "An unverified project claim.",
                "use_scopes": ["analysis", "recruiter_chat"],
            }
        ],
    )
    evidence_id = str(draft["record"]["evidence_id"])

    with CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
    ) as server:
        host, port = server.address
        missing_reason_request = Request(
            f"http://{host}:{port}/api/evidence/{quote(evidence_id)}/reject",
            method="POST",
            data=json.dumps({"expectedVersion": 1, "reason": "   "}).encode(
                "utf-8"
            ),
            headers={
                "Content-Type": "application/json",
                **_candidate_security_headers(host, port),
            },
        )
        with pytest.raises(HTTPError) as missing_reason_error:
            urlopen(missing_reason_request, timeout=10)

        assert missing_reason_error.value.code == 400
        assert _evidence_item(_workspace(host, port), evidence_id)["record"][
            "status"
        ] == "draft"

        _post_json(
            host,
            port,
            f"/api/evidence/{quote(evidence_id)}/reject",
            {
                "expectedVersion": 1,
                "reason": "The exact responsibility cannot yet be verified.",
            },
        )
        rejected = _evidence_item(_workspace(host, port), evidence_id)

        assert rejected["record"]["status"] == "rejected"
        assert rejected["record"]["rejection_reason"] == (
            "The exact responsibility cannot yet be verified."
        )
        assert evidence_service.confirmed_snapshot(purpose="analysis")[
            "claimCount"
        ] == 0
        assert evidence_service.confirmed_snapshot(purpose="recruiter_chat")[
            "claimCount"
        ] == 0
