from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
from typing import Sequence
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from PIL import Image

from desktop_reply_agent.candidate_web_server import CandidateWebServer
from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.source_document_multimodal_ingestion import (
    ImageAnalysisContext,
    OcrRecognition,
    VisualRecognition,
)
from desktop_reply_agent.source_document_multimodal_models import BoundingBox


CONTRACT_VERSION = "candidate_document_multimodal_web_v1"


@dataclass
class _LocalOcr:
    provider_id: str = "candidate_web_local_ocr"
    version: str = "1.0"
    local_only: bool = True
    calls: int = 0

    def recognize(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[OcrRecognition]:
        self.calls += 1
        return [
            OcrRecognition(
                text=(
                    "Resume scan C:\\Users\\Candidate\\private.png "
                    "api_key=super-secret"
                ),
                bounding_box=BoundingBox(
                    x=1,
                    y=2,
                    width=image.width - 2,
                    height=image.height - 3,
                    image_width=image.width,
                    image_height=image.height,
                ),
                confidence=0.42,
            )
        ]


@dataclass
class _ExternalVisualAnalyzer:
    provider_id: str = "candidate_web_external_visual"
    version: str = "2.0"
    external: bool = True
    calls: list[tuple[tuple[int, int], ImageAnalysisContext]] = field(
        default_factory=list
    )

    def analyze(
        self,
        image: Image.Image,
        *,
        context: ImageAnalysisContext,
    ) -> Sequence[VisualRecognition]:
        self.calls.append((image.size, context))
        return [
            VisualRecognition(
                summary="仅针对本人框选区域形成的架构图推断草稿",
                confidence=0.73,
            )
        ]


def _repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(CandidateProfile(display_name="Candidate"))
    return repository


def _static_root(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    root.mkdir()
    (root / "index.html").write_text(
        "<main>candidate multimodal contract</main>",
        encoding="utf-8",
    )
    return root


def _bootstrap(root: str) -> dict[str, str]:
    with urlopen(
        Request(f"{root}/api/session", headers={"Origin": root}),
        timeout=10,
    ) as response:
        payload = json.load(response)
        cookie = response.headers["Set-Cookie"].split(";", 1)[0]
    return {
        "Cookie": cookie,
        "Origin": root,
        "X-CSRF-Token": str(payload["csrfToken"]),
    }


def _response_json(
    request: Request,
    *,
    expected_status: int = 200,
) -> tuple[dict[str, object], object]:
    try:
        response = urlopen(request, timeout=20)
    except HTTPError as exc:
        payload = json.loads(exc.read().decode("utf-8"))
        assert exc.code == expected_status, payload
        return payload, exc.headers
    with response:
        payload = json.load(response)
        assert response.status == expected_status, payload
        return payload, response.headers


def _get(
    root: str,
    path: str,
    headers: dict[str, str] | None = None,
    *,
    expected_status: int = 200,
) -> tuple[dict[str, object], object]:
    return _response_json(
        Request(f"{root}{path}", headers=headers or {}),
        expected_status=expected_status,
    )


def _post_json(
    root: str,
    path: str,
    payload: dict[str, object],
    security_headers: dict[str, str],
    *,
    expected_status: int = 200,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, object]:
    result, _headers = _response_json(
        Request(
            f"{root}{path}",
            method="POST",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                **security_headers,
                **(extra_headers or {}),
            },
        ),
        expected_status=expected_status,
    )
    return result


def _png_bytes(*, color: str = "white") -> bytes:
    stream = BytesIO()
    Image.new("RGB", (40, 20), color).save(stream, format="PNG")
    return stream.getvalue()


def _import(
    root: str,
    security_headers: dict[str, str],
    *,
    content: bytes | None = None,
    filename: str = "candidate_scan.png",
    enable_visual: str = "false",
    enable_legacy_doc_conversion: str = "false",
    expected_status: int = 200,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, object]:
    result, _headers = _response_json(
        Request(
            f"{root}/api/documents/multimodal-import",
            method="POST",
            data=content if content is not None else _png_bytes(),
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote(filename),
                "X-Enable-OCR": "true",
                "X-DOCX-Embedded-Image-OCR": "false",
                "X-Enable-Legacy-DOC-Conversion": (
                    enable_legacy_doc_conversion
                ),
                "X-Enable-Visual-Analysis": enable_visual,
                **security_headers,
                **(extra_headers or {}),
            },
        ),
        expected_status=expected_status,
    )
    return result


def _assert_error_envelope(payload: dict[str, object], code: str) -> None:
    assert set(payload) == {"error", "meta"}
    assert payload["error"]["code"] == code  # type: ignore[index]
    assert isinstance(payload["error"]["message"], str)  # type: ignore[index]
    assert payload["error"]["details"] is not None  # type: ignore[index]
    assert len(payload["meta"]["requestId"]) == 32  # type: ignore[index]


def test_multimodal_routes_require_session_csrf_and_strict_upload_headers(
    tmp_path: Path,
) -> None:
    ocr = _LocalOcr()
    with CandidateWebServer(
        _repository(tmp_path),
        static_root=_static_root(tmp_path),
        port=0,
        multimodal_ocr_provider=ocr,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"

        unauthenticated, _ = _get(
            root,
            "/api/documents/multimodal-workspace",
            expected_status=401,
        )
        _assert_error_envelope(
            unauthenticated,
            "candidate_session_required",
        )
        security = _bootstrap(root)

        no_csrf = dict(security)
        no_csrf.pop("X-CSRF-Token")
        forbidden = _import(
            root,
            no_csrf,
            expected_status=403,
        )
        _assert_error_envelope(forbidden, "csrf_token_required")

        visual_enabled = _import(
            root,
            security,
            enable_visual="true",
            expected_status=403,
        )
        _assert_error_envelope(
            visual_enabled,
            "multimodal_operation_forbidden",
        )
        assert ocr.calls == 0

        unsupported_header = _import(
            root,
            security,
            expected_status=400,
            extra_headers={"X-Unexpected-Provider-Key": "secret"},
        )
        _assert_error_envelope(
            unsupported_header,
            "invalid_multimodal_request",
        )
        assert "secret" not in json.dumps(unsupported_header)

        legacy_required = _import(
            root,
            security,
            filename="legacy.doc",
            content=b"legacy",
            expected_status=422,
        )
        _assert_error_envelope(
            legacy_required,
            "legacy_doc_conversion_required",
        )
        legacy_unavailable = _import(
            root,
            security,
            filename="legacy.doc",
            content=b"legacy",
            enable_legacy_doc_conversion="true",
            expected_status=503,
        )
        _assert_error_envelope(
            legacy_unavailable,
            "legacy_doc_converter_unavailable",
        )

        connection = HTTPConnection(host, port, timeout=10)
        connection.putrequest("POST", "/api/documents/multimodal-import")
        oversized_headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(40 * 1024 * 1024 + 1),
            "X-File-Name": "oversized.png",
            "X-Enable-OCR": "true",
            "X-DOCX-Embedded-Image-OCR": "false",
            "X-Enable-Legacy-DOC-Conversion": "false",
            "X-Enable-Visual-Analysis": "false",
            **security,
        }
        for name, value in oversized_headers.items():
            connection.putheader(name, value)
        connection.endheaders()
        response = connection.getresponse()
        oversized = json.loads(response.read().decode("utf-8"))
        connection.close()
        assert response.status == 413
        _assert_error_envelope(oversized, "multimodal_document_too_large")


def test_import_get_review_and_cas_match_the_frozen_contract(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    with CandidateWebServer(
        repository,
        static_root=_static_root(tmp_path),
        port=0,
        multimodal_ocr_provider=_LocalOcr(),
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        security = _bootstrap(root)
        imported = _import(root, security)

        assert set(imported) == {
            "data",
            "workspace",
            "documentWorkspace",
            "multimodalWorkspace",
        }
        data = imported["data"]
        assert data["contractVersion"] == CONTRACT_VERSION
        assert data["created"] is True
        assert data["pendingReview"] == {
            "ocrSpanCount": 1,
            "visualDraftCount": 0,
            "lowConfidenceCount": 1,
        }
        assert data["providerCalls"] == {
            "ocr": 1,
            "pdfRasterizer": 0,
            "visual": 0,
            "legacyDocConverter": 0,
        }
        assert data["externalVisualAnalysisEnabled"] is False
        assert data["externalCallsPerformed"] is False
        serialized = json.dumps(imported, ensure_ascii=False)
        assert str(tmp_path.resolve()) not in serialized
        assert "source_path" not in serialized
        document_id = str(data["document"]["document_id"])

        workspace_response, headers = _get(
            root,
            "/api/documents/multimodal-workspace",
            security,
        )
        assert headers["Cache-Control"] == "no-store"
        workspace = workspace_response["data"]
        assert workspace["contractVersion"] == CONTRACT_VERSION
        assert workspace["summary"]["documentCount"] == 1
        assert workspace["externalCallsPerformed"] is False

        review_response, _ = _get(
            root,
            f"/api/documents/{quote(document_id)}/multimodal-review",
            security,
        )
        review = review_response["data"]
        assert set(review["pendingReview"]) == {
            "ocrSpanCount",
            "visualDraftCount",
            "lowConfidenceCount",
        }
        item = review["ocrSpans"][0]
        assert item["itemType"] == "ocr_span"
        assert item["pageIndex"] == 0
        assert item["imageIndex"] == 1
        assert item["reviewState"] == "pending"
        assert item["factStatus"] == "draft_only"
        review_serialized = json.dumps(review, ensure_ascii=False)
        assert "C:\\Users\\Candidate" not in review_serialized
        assert "super-secret" not in review_serialized

        stale = _post_json(
            root,
            (
                f"/api/documents/{quote(document_id)}/multimodal-review/"
                f"items/{quote(str(item['spanId']))}"
            ),
            {
                "itemType": "ocr_span",
                "expectedFingerprint": "stale-fingerprint",
                "expectedReviewFingerprint": review["reviewFingerprint"],
                "decision": "accept_as_evidence_draft",
                "correctedText": "本人确认后的项目架构说明",
            },
            security,
            expected_status=409,
        )
        _assert_error_envelope(stale, "multimodal_state_conflict")
        assert repository.list_candidate_evidence_records(profile_id="primary") == []

        accepted = _post_json(
            root,
            (
                f"/api/documents/{quote(document_id)}/multimodal-review/"
                f"items/{quote(str(item['spanId']))}"
            ),
            {
                "itemType": "ocr_span",
                "expectedFingerprint": item["fingerprint"],
                "expectedReviewFingerprint": review["reviewFingerprint"],
                "decision": "accept_as_evidence_draft",
                "correctedText": "本人确认后的项目架构说明",
            },
            security,
        )
        assert accepted["data"]["candidateFactCreated"] is False
        assert accepted["data"]["resumeEligible"] is False
        assert accepted["data"]["recruiterChatEligible"] is False
        assert accepted["data"]["evidenceDraftId"]
        assert accepted["reviewWorkspace"]["pendingReview"][
            "ocrSpanCount"
        ] == 0
        evidence = repository.get_candidate_evidence_record(
            str(accepted["data"]["evidenceDraftId"])
        )
        assert evidence is not None and evidence.status.value == "draft"
        assert repository.list_candidate_claims(evidence.evidence_id) == []


def test_external_visual_authorize_analyze_revoke_is_exact_and_draft_only(
    tmp_path: Path,
) -> None:
    analyzer = _ExternalVisualAnalyzer()
    with CandidateWebServer(
        _repository(tmp_path),
        static_root=_static_root(tmp_path),
        port=0,
        multimodal_ocr_provider=_LocalOcr(),
        external_visual_analyzer=analyzer,
    ) as server:
        host, port = server.address
        root = f"http://{host}:{port}"
        security = _bootstrap(root)
        imported = _import(root, security)
        document = imported["data"]["document"]
        document_id = str(document["document_id"])
        fingerprint = str(document["content_fingerprint"])

        authorization = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/external-visual-authorizations",
            {
                "expectedDocumentFingerprint": fingerprint,
                "analyzer": analyzer.provider_id,
                "purpose": "仅分析本人明确框选的架构图区块",
                "expiresAt": (
                    datetime.now(timezone.utc) + timedelta(minutes=15)
                ).isoformat(),
                "confirmed": True,
            },
            security,
        )
        grant = authorization["data"]
        assert grant["status"] == "granted"
        assert grant["externalCallPerformed"] is False
        assert analyzer.calls == []

        analyzed = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/external-visual-analysis",
            {
                "expectedDocumentFingerprint": fingerprint,
                "authorizationId": grant["authorizationId"],
                "selections": [
                    {
                        "pageIndex": 0,
                        "imageIndex": 1,
                        "boundingBox": {
                            "x": 10,
                            "y": 5,
                            "width": 20,
                            "height": 10,
                            "imageWidth": 40,
                            "imageHeight": 20,
                        },
                    }
                ],
            },
            security,
        )
        assert analyzed["data"] == {
            "selectedRegionCount": 1,
            "externalCallPerformed": True,
            "candidateFactCreated": False,
            "resumeEligible": False,
            "recruiterChatEligible": False,
        }
        assert len(analyzer.calls) == 1
        image_size, context = analyzer.calls[0]
        assert image_size == (20, 10)
        assert (context.page_index, context.image_index) == (0, 1)
        visual = analyzed["reviewWorkspace"]["visualDrafts"][0]
        assert visual["reviewState"] == "pending"
        assert visual["factStatus"] == "draft_only"
        assert visual["boundingBox"] == {
            "x": 10,
            "y": 5,
            "width": 20,
            "height": 10,
            "imageWidth": 40,
            "imageHeight": 20,
        }

        revoke_path = (
            f"/api/documents/{quote(document_id)}/external-visual-authorizations/"
            f"{quote(str(grant['authorizationId']))}/revoke"
        )
        revoked = _post_json(
            root,
            revoke_path,
            {"confirmed": True},
            security,
        )
        replay = _post_json(
            root,
            revoke_path,
            {"confirmed": True},
            security,
        )
        assert revoked["data"]["status"] == "revoked"
        assert revoked["data"]["externalCallPerformed"] is False
        assert replay["data"] == revoked["data"]


def test_external_visual_without_provider_is_503_and_scope_is_candidate_only(
    tmp_path: Path,
) -> None:
    with CandidateWebServer(
        _repository(tmp_path),
        static_root=_static_root(tmp_path),
        port=0,
        multimodal_ocr_provider=_LocalOcr(),
    ) as server:
        generic_source = tmp_path / "generic.png"
        Image.new("RGB", (20, 10), "black").save(generic_source, format="PNG")
        generic = server.source_document_multimodal_vault.import_document(
            generic_source,
            document_kind="generic",
            owner_type="none",
            owner_id="",
        )
        host, port = server.address
        root = f"http://{host}:{port}"
        security = _bootstrap(root)
        imported = _import(root, security)
        document = imported["data"]["document"]
        document_id = str(document["document_id"])

        unavailable = _post_json(
            root,
            f"/api/documents/{quote(document_id)}/external-visual-authorizations",
            {
                "expectedDocumentFingerprint": document["content_fingerprint"],
                "analyzer": "not-configured",
                "purpose": "仅分析选区",
                "expiresAt": (
                    datetime.now(timezone.utc) + timedelta(minutes=10)
                ).isoformat(),
                "confirmed": True,
            },
            security,
            expected_status=503,
        )
        _assert_error_envelope(
            unavailable,
            "external_visual_provider_unavailable",
        )

        workspace, _ = _get(
            root,
            "/api/documents/multimodal-workspace",
            security,
        )
        assert workspace["data"]["summary"]["documentCount"] == 1
        assert [
            item["documentId"] for item in workspace["data"]["documents"]
        ] == [document_id]
        hidden, _ = _get(
            root,
            (
                f"/api/documents/{quote(generic.document.document_id)}"
                "/multimodal-review"
            ),
            security,
            expected_status=404,
        )
        _assert_error_envelope(hidden, "candidate_document_not_found")
