from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from desktop_reply_agent.candidate_web_security import (
    CandidateWebSessionSecurity,
)
from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import (
    CandidateProfile,
    candidate_profile_fingerprint,
)
from desktop_reply_agent.career_store import CareerRepository


def _static_root(tmp_path: Path) -> Path:
    static_root = tmp_path / "dist"
    static_root.mkdir()
    (static_root / "index.html").write_text(
        "<main>candidate security boundary</main>",
        encoding="utf-8",
    )
    return static_root


def _repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="Security Candidate",
            target_roles=["AI Engineer"],
        )
    )
    return repository


def _bootstrap(root: str) -> tuple[dict[str, object], dict[str, str], str]:
    request = Request(
        f"{root}/api/session",
        headers={"Origin": root},
    )
    with urlopen(request, timeout=5) as response:
        payload = json.load(response)
        set_cookie = response.headers["Set-Cookie"]
    cookie = set_cookie.split(";", 1)[0]
    return (
        payload,
        {
            "Cookie": cookie,
            "Origin": root,
            "X-CSRF-Token": str(payload["csrfToken"]),
        },
        set_cookie,
    )


def _error(request: Request) -> HTTPError:
    with pytest.raises(HTTPError) as caught:
        urlopen(request, timeout=5)
    network_error = caught.value
    try:
        body = network_error.read()
    finally:
        network_error.close()
    return HTTPError(
        network_error.url,
        network_error.code,
        network_error.reason,
        network_error.headers,
        BytesIO(body),
    )


def test_candidate_web_close_waits_for_in_flight_request(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    server = CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
    )
    request_entered = threading.Event()
    release_request = threading.Event()
    request_finished = threading.Event()
    close_finished = threading.Event()
    request_errors: list[BaseException] = []
    close_errors: list[BaseException] = []
    original_snapshot = server.projection.snapshot

    def blocking_snapshot() -> dict[str, object]:
        request_entered.set()
        if not release_request.wait(timeout=5):
            raise RuntimeError("test request was not released")
        return original_snapshot()

    def request_workspace() -> None:
        try:
            host, port = server.address
            with urlopen(f"http://{host}:{port}/api/workspace", timeout=5) as response:
                json.load(response)
        except BaseException as exc:  # pragma: no cover - asserted in main thread
            request_errors.append(exc)
        finally:
            request_finished.set()

    def close_server() -> None:
        try:
            server.close()
        except BaseException as exc:  # pragma: no cover - asserted in main thread
            close_errors.append(exc)
        finally:
            close_finished.set()

    server.projection.snapshot = blocking_snapshot  # type: ignore[method-assign]
    server.start()
    request_thread = threading.Thread(target=request_workspace)
    close_thread = threading.Thread(target=close_server)
    try:
        request_thread.start()
        assert request_entered.wait(timeout=2)
        close_thread.start()
        assert not close_finished.wait(timeout=0.2)
        release_request.set()
        assert request_finished.wait(timeout=5)
        assert close_finished.wait(timeout=5)
    finally:
        release_request.set()
        request_thread.join(timeout=5)
        close_thread.join(timeout=5)
        if not close_finished.is_set():
            server.close()

    assert request_errors == []
    assert close_errors == []
    assert not request_thread.is_alive()
    assert not close_thread.is_alive()


def test_candidate_web_session_is_high_entropy_and_response_is_hardened(
    tmp_path: Path,
) -> None:
    first_policy = CandidateWebSessionSecurity(port=4328)
    second_policy = CandidateWebSessionSecurity(port=4328)
    assert first_policy.csrf_token != second_policy.csrf_token
    assert first_policy.session_cookie_header != second_policy.session_cookie_header
    assert len(first_policy.csrf_token) >= 64

    with CandidateWebServer(
        _repository(tmp_path),
        static_root=_static_root(tmp_path),
        port=0,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        with urlopen(root, timeout=5) as response:
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert response.headers["X-Frame-Options"] == "DENY"
            assert response.headers["Referrer-Policy"] == "no-referrer"
            assert "frame-ancestors 'none'" in response.headers[
                "Content-Security-Policy"
            ]
            first_request_id = response.headers["X-Request-ID"]

        payload, security_headers, set_cookie = _bootstrap(root)
        session_token = security_headers["Cookie"].split("=", 1)[1]

        assert len(session_token) >= 64
        assert session_token != payload["csrfToken"]
        assert session_token not in json.dumps(payload)
        assert "HttpOnly" in set_cookie
        assert "SameSite=Strict" in set_cookie
        assert "Path=/api" in set_cookie
        assert len(first_request_id) == 32


def test_candidate_web_post_authentication_fails_closed(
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
        endpoint = f"{root}/api/profile/preferences"
        fingerprint = candidate_profile_fingerprint(repository.load_profile())
        body = json.dumps(
            {
                "expectedProfileFingerprint": fingerprint,
                "preferences": {"targetRoles": ["Unauthorized Role"]},
            }
        ).encode("utf-8")

        missing_origin = _error(
            Request(
                endpoint,
                method="POST",
                data=body,
                headers={"Content-Type": "application/json"},
            )
        )
        assert missing_origin.code == 403

        missing_session = _error(
            Request(
                endpoint,
                method="POST",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "Origin": root,
                },
            )
        )
        assert missing_session.code == 401

        _, security_headers, _ = _bootstrap(root)
        missing_csrf_headers = dict(security_headers)
        missing_csrf_headers.pop("X-CSRF-Token")
        missing_csrf = _error(
            Request(
                endpoint,
                method="POST",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    **missing_csrf_headers,
                },
            )
        )
        assert missing_csrf.code == 403

        wrong_csrf = _error(
            Request(
                endpoint,
                method="POST",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    **security_headers,
                    "X-CSRF-Token": "not-the-session-csrf-token",
                },
            )
        )
        assert wrong_csrf.code == 403

        wrong_origin = _error(
            Request(
                endpoint,
                method="POST",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    **security_headers,
                    "Origin": "http://attacker.example",
                },
            )
        )
        assert wrong_origin.code == 403

        wrong_host = _error(
            Request(
                endpoint,
                method="POST",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    **security_headers,
                    "Host": f"attacker.example:{port}",
                },
            )
        )
        assert wrong_host.code == 400
        assert wrong_host.headers["X-Request-ID"]
        assert repository.load_profile().target_roles == ["AI Engineer"]


def test_candidate_web_enforces_json_and_keeps_document_upload_compatible(
    tmp_path: Path,
) -> None:
    with CandidateWebServer(
        _repository(tmp_path),
        static_root=_static_root(tmp_path),
        port=0,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        _, security_headers, _ = _bootstrap(root)

        wrong_json_type = _error(
            Request(
                f"{root}/api/requirements/sync",
                method="POST",
                data=b"{}",
                headers={
                    "Content-Type": "text/plain",
                    **security_headers,
                },
            )
        )
        assert wrong_json_type.code == 415

        wrong_upload_type = _error(
            Request(
                f"{root}/api/documents/import",
                method="POST",
                data=b"# candidate source",
                headers={
                    "Content-Type": "application/json",
                    "X-File-Name": quote("candidate.md"),
                    **security_headers,
                },
            )
        )
        assert wrong_upload_type.code == 415

        upload_request = Request(
            f"{root}/api/documents/import",
            method="POST",
            data=b"# candidate source\n\nVerified local material.",
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("candidate.md"),
                **security_headers,
            },
        )
        with urlopen(upload_request, timeout=10) as response:
            payload = json.load(response)

        assert payload["created"] is True
        assert response.headers["X-Request-ID"]


def test_candidate_web_rejects_cross_origin_session_bootstrap(
    tmp_path: Path,
) -> None:
    with CandidateWebServer(
        _repository(tmp_path),
        static_root=_static_root(tmp_path),
        port=0,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        invalid_origin = _error(
            Request(
                f"{root}/api/session",
                headers={"Origin": "http://attacker.example"},
            )
        )

        assert invalid_origin.code == 403
        assert invalid_origin.headers.get("Access-Control-Allow-Origin") is None


def test_candidate_web_preference_drafts_are_csrf_guarded_cas_and_audited(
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
        _, security_headers, _ = _bootstrap(root)

        with urlopen(
            Request(
                f"{root}/api/profile/preferences",
                headers={"Origin": root},
            ),
            timeout=5,
        ) as response:
            initial = json.load(response)["data"]

        create_body = json.dumps(
            {
                "profileId": "primary",
                "expectedPreferenceFingerprint": initial[
                    "preferenceFingerprint"
                ],
                "patch": {
                    "targetRoles": ["Agent Platform Engineer"],
                    "preferredCities": ["Shanghai"],
                },
                "source": "ai_assistant",
            }
        ).encode("utf-8")
        create_request = Request(
            f"{root}/api/profile/preference_drafts",
            method="POST",
            data=create_body,
            headers={
                "Content-Type": "application/json",
                **security_headers,
            },
        )
        with urlopen(create_request, timeout=5) as response:
            created = json.load(response)["data"]

        with urlopen(
            Request(
                f"{root}/api/profile/preference_drafts/"
                f"{quote(created['draftId'])}",
                headers={"Origin": root},
            ),
            timeout=5,
        ) as response:
            fetched = json.load(response)["data"]

        apply_body = json.dumps(
            {
                "expectedPreferenceFingerprint": initial[
                    "preferenceFingerprint"
                ],
                "confirmed": True,
                "authorizationNote": "User confirmed the AI preview.",
            }
        ).encode("utf-8")
        apply_request = Request(
            f"{root}/api/profile/preference_drafts/"
            f"{quote(created['draftId'])}/apply",
            method="POST",
            data=apply_body,
            headers={
                "Content-Type": "application/json",
                **security_headers,
            },
        )
        with urlopen(apply_request, timeout=10) as response:
            applied = json.load(response)["data"]

        stale = _error(create_request)
        stale_payload = json.load(stale)
        spoofed_actor = _error(
            Request(
                f"{root}/api/profile/preference_drafts",
                method="POST",
                data=json.dumps(
                    {
                        "expectedPreferenceFingerprint": applied["preferences"][
                            "preferenceFingerprint"
                        ],
                        "patch": {"targetRoles": ["Spoofed"]},
                        "source": "dashboard",
                        "actor": "codex",
                    }
                ).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    **security_headers,
                },
            )
        )
        missing_csrf_headers = dict(security_headers)
        missing_csrf_headers.pop("X-CSRF-Token")
        missing_csrf = _error(
            Request(
                f"{root}/api/profile/preference_drafts",
                method="POST",
                data=create_body,
                headers={
                    "Content-Type": "application/json",
                    **missing_csrf_headers,
                },
            )
        )

        assert created["actor"] == "other_ai"
        assert created["source"] == "ai_assistant"
        assert fetched["draftId"] == created["draftId"]
        assert applied["applied"] is True
        assert applied["audit"]["actor"] == "user"
        assert applied["audit"]["source"] == "ai_assistant"
        assert applied["preferences"]["factFingerprint"] == initial[
            "factFingerprint"
        ]
        assert repository.load_profile().skills == []
        assert stale.code == 409
        assert stale_payload["error"]["code"] == "preference_conflict"
        assert spoofed_actor.code == 400
        assert missing_csrf.code == 403
