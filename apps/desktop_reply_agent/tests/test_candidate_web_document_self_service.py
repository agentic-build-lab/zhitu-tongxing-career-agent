from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_store import CareerRepository


def _static_root(tmp_path: Path) -> Path:
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate document self service</main>",
        encoding="utf-8",
    )
    return static_root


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
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def _post_access(
    host: str,
    port: int,
    *,
    document_id: str,
    granted: bool,
) -> dict[str, object]:
    request = Request(
        (
            f"http://{host}:{port}/api/documents/"
            f"{quote(document_id)}/access"
        ),
        method="POST",
        data=json.dumps({"granted": granted}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            **_candidate_security_headers(host, port),
        },
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def test_duplicate_self_service_import_preserves_existing_access(
    tmp_path: Path,
) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(display_name="Candidate"))
    content = (
        "# Candidate publication\n\n"
        "This local source supports a bounded candidate evidence proposal."
    ).encode("utf-8")

    with CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
    ) as server:
        host, port = server.address
        first = _post_document(
            host,
            port,
            filename="publication.md",
            content=content,
        )
        first_document = first["document"]
        assert isinstance(first_document, dict)
        document_id = str(first_document["document_id"])

        assert first["created"] is True
        assert first_document["codex_access_granted"] is False

        granted = _post_access(
            host,
            port,
            document_id=document_id,
            granted=True,
        )
        granted_documents = granted["workspace"]["candidateDocuments"]
        assert isinstance(granted_documents, list)
        assert granted_documents[0]["codex_access_granted"] is True

        duplicate = _post_document(
            host,
            port,
            filename="same_content_different_name.md",
            content=content,
        )
        duplicate_document = duplicate["document"]
        assert isinstance(duplicate_document, dict)
        workspace_documents = duplicate["workspace"]["candidateDocuments"]

        assert duplicate["created"] is False
        assert duplicate_document["document_id"] == document_id
        assert duplicate_document["codex_access_granted"] is True
        assert isinstance(workspace_documents, list)
        assert len(workspace_documents) == 1
        assert workspace_documents[0]["document_id"] == document_id
        assert workspace_documents[0]["codex_access_granted"] is True
        assert "source_path" not in json.dumps(
            duplicate,
            ensure_ascii=False,
        )
