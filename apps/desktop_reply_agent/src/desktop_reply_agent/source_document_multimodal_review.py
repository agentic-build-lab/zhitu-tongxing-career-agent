from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Sequence
from uuid import uuid4

from .candidate_evidence import CandidateEvidenceService
from .source_document_multimodal_ingestion import (
    MAX_IMAGE_PIXELS_PER_FRAME,
    MAX_INPUT_BYTES,
    MAX_PDF_PAGES,
    MultimodalIngestionOptions,
    SourceDocumentMultimodalIngestionService,
    VisualAnalysisSelection,
)
from .source_document_multimodal_models import (
    LOW_CONFIDENCE_THRESHOLD,
    BoundingBox,
    ExternalImageAnalysisAuthorization,
    MultimodalIngestionBundle,
    MultimodalIngestionRun,
    OcrSpan,
    VisualInferenceDraft,
    semantic_fingerprint,
)
from .source_document_multimodal_repository import (
    SourceDocumentMultimodalRepository,
)
from .source_document_repository import SourceDocumentRepository


MULTIMODAL_WEB_CONTRACT_VERSION = "candidate_document_multimodal_web_v1"
REVIEW_ACTIONS = frozenset({"accept_as_evidence_draft", "reject"})
REVIEW_ITEM_TYPES = frozenset({"ocr_span", "visual_inference"})
P0_EXTENSIONS = (
    ".bmp",
    ".docx",
    ".jpeg",
    ".jpg",
    ".pdf",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
)
P1_EXTENSIONS = (".csv", ".htm", ".html", ".odt", ".pptx", ".rtf", ".xlsx")
CONDITIONAL_EXTENSIONS = (".doc",)
BLOCKED_EXTENSIONS = (
    ".7z",
    ".bin",
    ".docm",
    ".exe",
    ".jar",
    ".pptm",
    ".rar",
    ".xlsm",
    ".zip",
)
_DECISION_EVENT_TYPES = {
    "accept_as_evidence_draft": "multimodal_review_accepted_as_evidence_draft",
    "reject": "multimodal_review_rejected",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_timestamp(value: str, label: str) -> datetime:
    normalized = str(value).strip()
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _safe_source_reference(document_id: str, item_id: str, fingerprint: str) -> str:
    digest = sha256(f"{document_id}:{item_id}:{fingerprint}".encode("utf-8")).hexdigest()
    return f"source_document_multimodal_review:{digest}"


def _public_number(value: float) -> int | float:
    numeric = float(value)
    return int(numeric) if numeric.is_integer() else numeric


def _public_bounding_box(value: BoundingBox | None) -> dict[str, int | float] | None:
    if value is None:
        return None
    value.validate()
    return {
        "x": _public_number(value.x),
        "y": _public_number(value.y),
        "width": _public_number(value.width),
        "height": _public_number(value.height),
        "imageWidth": value.image_width,
        "imageHeight": value.image_height,
    }


def _run_payload(run: MultimodalIngestionRun) -> dict[str, Any]:
    run.validate()
    return {
        "runId": run.run_id,
        "documentId": run.document_id,
        "status": run.status,
        "detectedMime": run.detected_mime,
        "fileSuffix": run.file_suffix,
        "extractorVersion": run.extractor_version,
        "warnings": list(run.warnings),
        "structureSegmentCount": run.structure_segment_count,
        "ocrSpanCount": run.ocr_span_count,
        "visualDraftCount": run.visual_draft_count,
        "createdAt": run.created_at,
    }


class CandidateDocumentMultimodalReviewService:
    """Candidate-only review and explicit external visual-analysis boundary.

    OCR and visual output remains draft-only.  Accepting an item creates an
    empty-claim evidence draft; it never creates a candidate fact and never
    makes content eligible for a resume or recruiter-chat response.
    """

    def __init__(
        self,
        career_repository: object,
        *,
        multimodal_ingestion: SourceDocumentMultimodalIngestionService | None = None,
        profile_id: str = "primary",
    ) -> None:
        self.career_repository = career_repository
        self.multimodal_repository = SourceDocumentMultimodalRepository(
            career_repository
        )
        self.source_repository = SourceDocumentRepository(career_repository)
        self.evidence_service = CandidateEvidenceService(career_repository)
        self.profile_id = str(profile_id).strip()
        if not self.profile_id:
            raise ValueError("candidate profile id is required")
        self.multimodal_ingestion = multimodal_ingestion
        if multimodal_ingestion is not None and (
            multimodal_ingestion.repository.path.resolve()
            != self.multimodal_repository.path.resolve()
        ):
            raise ValueError("multimodal review and ingestion must share one database")
        analyzer = (
            multimodal_ingestion.visual_analyzer
            if multimodal_ingestion is not None
            else None
        )
        if analyzer is not None and getattr(analyzer, "external", False) is True:
            self.available_external_visual_analyzers = (
                str(getattr(analyzer, "provider_id", "")).strip(),
            )
        else:
            self.available_external_visual_analyzers = ()
        self.legacy_doc_converter_available = bool(
            multimodal_ingestion is not None
            and multimodal_ingestion.legacy_doc_converter is not None
        )

    def _require_active_document(self, document_id: str):
        document = self.source_repository.get_document(str(document_id).strip())
        if document is None:
            raise ValueError("active candidate source document does not exist")
        if (
            document.document_kind != "candidate"
            or document.owner_type != "candidate_profile"
            or document.owner_id != self.profile_id
        ):
            raise PermissionError("source document is outside the candidate profile scope")
        return document

    def _run_ids(self, document_id: str) -> list[str]:
        with self.multimodal_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT run_id FROM source_document_multimodal_ingestion_runs
                WHERE document_id = ?
                ORDER BY created_at DESC, run_id DESC
                """,
                (document_id,),
            ).fetchall()
        return [str(row["run_id"]) for row in rows]

    def _bundles(self, document_id: str) -> list[MultimodalIngestionBundle]:
        bundles: list[MultimodalIngestionBundle] = []
        for run_id in self._run_ids(document_id):
            bundle = self.multimodal_repository.get_bundle(run_id)
            if bundle is None:
                raise RuntimeError("multimodal ingestion run disappeared")
            bundles.append(bundle)
        return bundles

    def _decision(
        self,
        document_id: str,
        item_id: str,
        item_fingerprint: str,
    ) -> dict[str, str]:
        with self.multimodal_repository._connection() as connection:
            row = connection.execute(
                """
                SELECT event_type, payload_json, created_at
                FROM source_document_multimodal_audit_events
                WHERE document_id = ? AND target_id = ?
                  AND event_type IN (?, ?)
                ORDER BY created_at DESC, audit_id DESC LIMIT 1
                """,
                (
                    document_id,
                    item_id,
                    _DECISION_EVENT_TYPES["accept_as_evidence_draft"],
                    _DECISION_EVENT_TYPES["reject"],
                ),
            ).fetchone()
        if row is None:
            return {
                "action": "pending",
                "evidenceDraftId": "",
                "correctedTextSha256": "",
                "decidedAt": "",
            }
        payload = dict(json.loads(str(row["payload_json"])))
        if str(payload.get("item_fingerprint", "")) != item_fingerprint:
            raise RuntimeError("review decision no longer matches the source artifact")
        action = str(payload.get("action", ""))
        if action not in REVIEW_ACTIONS:
            raise RuntimeError("multimodal review audit action is invalid")
        expected = semantic_fingerprint(
            {
                "itemFingerprint": item_fingerprint,
                "action": action,
                "evidenceDraftId": str(payload.get("evidence_draft_id", "")),
                "correctedTextSha256": str(
                    payload.get("corrected_text_sha256", "")
                ),
                "previousReviewFingerprint": str(
                    payload.get("previous_review_fingerprint", "")
                ),
            }
        )
        if str(payload.get("decision_fingerprint", "")) != expected:
            raise RuntimeError("multimodal review audit fingerprint mismatch")
        return {
            "action": action,
            "evidenceDraftId": str(payload.get("evidence_draft_id", "")),
            "correctedTextSha256": str(payload.get("corrected_text_sha256", "")),
            "decidedAt": str(row["created_at"]),
        }

    @staticmethod
    def _ocr_payload(item: OcrSpan) -> dict[str, Any]:
        return {
            "itemType": "ocr_span",
            "spanId": item.span_id,
            "fingerprint": item.fingerprint(),
            "text": item.text,
            "pageIndex": item.page_index,
            "imageIndex": item.image_index,
            "boundingBox": _public_bounding_box(item.bounding_box),
            "engine": item.engine,
            "engineVersion": item.engine_version,
            "confidence": float(item.confidence),
            "lowConfidenceThreshold": float(item.low_confidence_threshold),
            "lowConfidence": item.low_confidence,
            "rotationDegrees": item.rotation_degrees,
            "reviewState": "pending",
            "factStatus": "draft_only",
            "resumeEligible": False,
            "recruiterChatEligible": False,
        }

    @staticmethod
    def _visual_payload(item: VisualInferenceDraft) -> dict[str, Any]:
        threshold = float(LOW_CONFIDENCE_THRESHOLD)
        return {
            "itemType": "visual_inference",
            "draftId": item.draft_id,
            "fingerprint": item.fingerprint(),
            "summary": item.summary,
            "pageIndex": item.page_index,
            "imageIndex": item.image_index,
            "boundingBox": _public_bounding_box(item.bounding_box),
            "analyzer": item.analyzer,
            "analyzerVersion": item.analyzer_version,
            "confidence": float(item.confidence),
            "lowConfidenceThreshold": threshold,
            "lowConfidence": float(item.confidence) < threshold,
            "externalAnalyzer": item.external_analyzer,
            "authorizationId": item.authorization_id,
            "reviewState": "pending",
            "factStatus": "draft_only",
            "resumeEligible": False,
            "recruiterChatEligible": False,
        }

    def _authorization_models(
        self,
        document_id: str,
    ) -> list[ExternalImageAnalysisAuthorization]:
        with self.multimodal_repository._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM source_document_image_analysis_authorizations
                WHERE document_id = ?
                ORDER BY created_at DESC, authorization_id DESC
                """,
                (document_id,),
            ).fetchall()
        return [
            self.multimodal_repository._authorization_from_row(row) for row in rows
        ]

    @staticmethod
    def _authorization_payload(
        authorization: ExternalImageAnalysisAuthorization,
    ) -> dict[str, Any]:
        return {
            "authorizationId": authorization.authorization_id,
            "documentId": authorization.document_id,
            "analyzer": authorization.analyzer,
            "purpose": authorization.purpose,
            "status": authorization.status,
            "expiresAt": authorization.expires_at,
            "createdAt": authorization.created_at,
            "externalCallPerformed": False,
        }

    def review_workspace(self, document_id: str) -> dict[str, Any]:
        document = self._require_active_document(document_id)
        bundles = self._bundles(document.document_id)
        if not bundles:
            raise ValueError("candidate document has no multimodal ingestion run")
        ocr_items: dict[str, OcrSpan] = {}
        visual_items: dict[str, VisualInferenceDraft] = {}
        for bundle in bundles:
            for item in bundle.ocr_spans:
                ocr_items.setdefault(item.span_id, item)
            for item in bundle.visual_drafts:
                visual_items.setdefault(item.draft_id, item)

        pending_ocr: list[dict[str, Any]] = []
        pending_visual: list[dict[str, Any]] = []
        for item in ocr_items.values():
            fingerprint = item.fingerprint()
            if self._decision(document.document_id, item.span_id, fingerprint)[
                "action"
            ] == "pending":
                pending_ocr.append(self._ocr_payload(item))
        for item in visual_items.values():
            fingerprint = item.fingerprint()
            if self._decision(document.document_id, item.draft_id, fingerprint)[
                "action"
            ] == "pending":
                pending_visual.append(self._visual_payload(item))
        pending_ocr.sort(
            key=lambda item: (
                int(item["pageIndex"]),
                int(item["imageIndex"]),
                str(item["spanId"]),
            )
        )
        pending_visual.sort(
            key=lambda item: (
                int(item["pageIndex"]),
                int(item["imageIndex"]),
                str(item["draftId"]),
            )
        )

        now = _utc_now()
        authorizations = self._authorization_models(document.document_id)
        active_authorizations = [
            item
            for item in authorizations
            if item.is_active_at(now)
            and item.analyzer in self.available_external_visual_analyzers
        ]
        review_fingerprint = semantic_fingerprint(
            {
                "contractVersion": MULTIMODAL_WEB_CONTRACT_VERSION,
                "documentId": document.document_id,
                "documentFingerprint": document.content_fingerprint,
                "latestRunFingerprint": bundles[0].run.fingerprint(),
                "pendingOcr": [
                    [item["spanId"], item["fingerprint"]] for item in pending_ocr
                ],
                "pendingVisual": [
                    [item["draftId"], item["fingerprint"]]
                    for item in pending_visual
                ],
                "authorizations": [item.fingerprint() for item in authorizations],
            }
        )
        return {
            "contractVersion": MULTIMODAL_WEB_CONTRACT_VERSION,
            "documentId": document.document_id,
            "reviewFingerprint": review_fingerprint,
            "run": _run_payload(bundles[0].run),
            "pendingReview": {
                "ocrSpanCount": len(pending_ocr),
                "visualDraftCount": len(pending_visual),
                "lowConfidenceCount": sum(
                    bool(item["lowConfidence"])
                    for item in (*pending_ocr, *pending_visual)
                ),
            },
            "ocrSpans": pending_ocr,
            "visualDrafts": pending_visual,
            "externalVisualAnalysis": {
                "defaultEnabled": False,
                "authorizationRequired": True,
                "activeAuthorization": (
                    self._authorization_payload(active_authorizations[0])
                    if active_authorizations
                    else None
                ),
                "availableAnalyzers": list(
                    self.available_external_visual_analyzers
                ),
            },
            "safety": {
                "reviewRequiredBeforeEvidenceDraft": True,
                "evidenceDraftRequiresSeparateFactConfirmation": True,
                "unconfirmedResumeUseAllowed": False,
                "unconfirmedRecruiterChatUseAllowed": False,
            },
            "externalCallsPerformed": False,
        }

    def workspace(self) -> dict[str, Any]:
        documents = self.source_repository.list_documents(
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id=self.profile_id,
            include_inactive=False,
            limit=500,
        )
        summaries: list[dict[str, Any]] = []
        for document in documents:
            if not self._run_ids(document.document_id):
                continue
            review = self.review_workspace(document.document_id)
            active_count = sum(
                item.is_active_at(_utc_now())
                and item.analyzer in self.available_external_visual_analyzers
                for item in self._authorization_models(document.document_id)
            )
            summaries.append(
                {
                    "documentId": document.document_id,
                    "run": review["run"],
                    "pendingOcrCount": review["pendingReview"]["ocrSpanCount"],
                    "pendingVisualCount": review["pendingReview"][
                        "visualDraftCount"
                    ],
                    "lowConfidenceCount": review["pendingReview"][
                        "lowConfidenceCount"
                    ],
                    "externalVisualAuthorizationCount": active_count,
                    "reviewFingerprint": review["reviewFingerprint"],
                }
            )
        return {
            "contractVersion": MULTIMODAL_WEB_CONTRACT_VERSION,
            "summary": {
                "documentCount": len(summaries),
                "pendingOcrCount": sum(
                    item["pendingOcrCount"] for item in summaries
                ),
                "pendingVisualCount": sum(
                    item["pendingVisualCount"] for item in summaries
                ),
                "lowConfidenceCount": sum(
                    item["lowConfidenceCount"] for item in summaries
                ),
                "externalVisualAuthorizationCount": sum(
                    item["externalVisualAuthorizationCount"] for item in summaries
                ),
            },
            "capabilities": {
                "supportedExtensions": {
                    "p0": list(P0_EXTENSIONS),
                    "p1": list(P1_EXTENSIONS),
                    "conditional": list(CONDITIONAL_EXTENSIONS),
                },
                "blockedExtensions": list(BLOCKED_EXTENSIONS),
                "legacyDocRequiresSafeLocalConverter": True,
                "legacyDocConverterAvailable": self.legacy_doc_converter_available,
                "maxBytes": MAX_INPUT_BYTES,
                "maxPixels": MAX_IMAGE_PIXELS_PER_FRAME,
                "maxPages": MAX_PDF_PAGES,
                "docxEmbeddedImageOcrOptIn": True,
                "externalVisualDefaultEnabled": False,
                "externalVisualAuthorizationRequired": True,
                "externalVisualAnalyzers": list(
                    self.available_external_visual_analyzers
                ),
            },
            "documents": summaries,
            "safety": {
                "macrosExecuted": False,
                "formulaScriptsExecuted": False,
                "archiveExtractionAllowed": False,
                "externalVisualDefaultEnabled": False,
                "unconfirmedResumeUseAllowed": False,
                "unconfirmedRecruiterChatUseAllowed": False,
            },
            "externalCallsPerformed": False,
        }

    def _item(
        self,
        document_id: str,
        item_id: str,
        item_type: str,
    ) -> OcrSpan | VisualInferenceDraft:
        table = (
            "source_document_ocr_spans_v2"
            if item_type == "ocr_span"
            else "source_document_visual_inference_drafts_v2"
        )
        id_column = "span_id" if item_type == "ocr_span" else "draft_id"
        with self.multimodal_repository._connection() as connection:
            row = connection.execute(
                f"SELECT payload_json, fingerprint FROM {table} "
                f"WHERE document_id = ? AND {id_column} = ?",
                (document_id, item_id),
            ).fetchone()
        if row is None:
            raise ValueError("multimodal review item does not exist")
        payload = dict(json.loads(str(row["payload_json"])))
        item: OcrSpan | VisualInferenceDraft
        item = (
            OcrSpan.from_dict(payload)
            if item_type == "ocr_span"
            else VisualInferenceDraft.from_dict(payload)
        )
        if item.fingerprint() != str(row["fingerprint"]):
            raise RuntimeError("multimodal review item fingerprint mismatch")
        return item

    def decide(
        self,
        document_id: str,
        item_id: str,
        *,
        item_type: str,
        expected_item_fingerprint: str,
        expected_review_fingerprint: str,
        action: str,
        corrected_text: str | None = None,
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("only the user can review OCR or visual drafts")
        normalized_type = str(item_type).strip()
        if normalized_type not in REVIEW_ITEM_TYPES:
            raise ValueError("multimodal review item type is invalid")
        normalized_action = str(action).strip()
        if normalized_action not in REVIEW_ACTIONS:
            raise ValueError("multimodal review action is invalid")
        normalized_item_id = str(item_id).strip()
        document = self._require_active_document(document_id)
        item = self._item(document.document_id, normalized_item_id, normalized_type)
        item_fingerprint = item.fingerprint()
        if str(expected_item_fingerprint).strip() != item_fingerprint:
            raise RuntimeError("multimodal review item changed; reload and retry")
        current_decision = self._decision(
            document.document_id,
            normalized_item_id,
            item_fingerprint,
        )
        normalized_correction = ""
        if normalized_action == "accept_as_evidence_draft":
            if not isinstance(corrected_text, str):
                raise ValueError("accepted review requires corrected text")
            normalized_correction = corrected_text.strip()
            if (
                not normalized_correction
                or len(normalized_correction) > 8_000
                or "\x00" in normalized_correction
            ):
                raise ValueError("corrected text is empty or exceeds the safe limit")
        elif corrected_text is not None:
            raise ValueError("rejected review must not include corrected text")
        corrected_hash = (
            sha256(normalized_correction.encode("utf-8")).hexdigest()
            if normalized_correction
            else ""
        )
        if current_decision["action"] != "pending":
            if (
                current_decision["action"] == normalized_action
                and current_decision["correctedTextSha256"] == corrected_hash
            ):
                return self._decision_result(
                    normalized_item_id,
                    normalized_action,
                    current_decision["evidenceDraftId"],
                )
            raise RuntimeError("multimodal review item already has a terminal decision")
        current_workspace = self.review_workspace(document.document_id)
        if (
            str(expected_review_fingerprint).strip()
            != current_workspace["reviewFingerprint"]
        ):
            raise RuntimeError("multimodal review workspace changed; reload and retry")

        evidence_draft_id = ""
        if normalized_action == "accept_as_evidence_draft":
            evidence_draft_id = "candidate_evidence_multimodal_" + sha256(
                (
                    f"{normalized_item_id}:{item_fingerprint}:"
                    f"{corrected_hash}"
                ).encode("utf-8")
            ).hexdigest()[:32]
            existing = self.career_repository.get_candidate_evidence_record(
                evidence_draft_id
            )
            if existing is None:
                label = "OCR" if isinstance(item, OcrSpan) else "视觉推断"
                self.evidence_service.create_draft(
                    evidence_id=evidence_draft_id,
                    profile_id=self.profile_id,
                    evidence_type="other",
                    title=(
                        f"{label}核对草稿 · 第{item.page_index}页 / "
                        f"图{item.image_index}"
                    ),
                    objective=(
                        f"{label}经本人核对后的证据草稿：{normalized_correction}"
                    )[:2000],
                    source_references=[
                        _safe_source_reference(
                            document.document_id,
                            normalized_item_id,
                            item_fingerprint,
                        )
                    ],
                    source_kind="document_import",
                    claims=[],
                )
        decision_fingerprint = semantic_fingerprint(
            {
                "itemFingerprint": item_fingerprint,
                "action": normalized_action,
                "evidenceDraftId": evidence_draft_id,
                "correctedTextSha256": corrected_hash,
                "previousReviewFingerprint": current_workspace[
                    "reviewFingerprint"
                ],
            }
        )
        self.multimodal_repository.append_audit_event(
            document_id=document.document_id,
            event_type=_DECISION_EVENT_TYPES[normalized_action],
            target_id=normalized_item_id,
            actor="user",
            payload={
                "action": normalized_action,
                "item_type": normalized_type,
                "item_fingerprint": item_fingerprint,
                "previous_review_fingerprint": current_workspace[
                    "reviewFingerprint"
                ],
                "decision_fingerprint": decision_fingerprint,
                "corrected_text_sha256": corrected_hash,
                "evidence_draft_id": evidence_draft_id,
                "candidate_fact_created": False,
            },
        )
        return self._decision_result(
            normalized_item_id,
            normalized_action,
            evidence_draft_id,
        )

    @staticmethod
    def _decision_result(
        item_id: str,
        action: str,
        evidence_draft_id: str,
    ) -> dict[str, Any]:
        return {
            "itemId": item_id,
            "decision": action,
            "evidenceDraftId": evidence_draft_id,
            "candidateFactCreated": False,
            "resumeEligible": False,
            "recruiterChatEligible": False,
        }

    def grant_external_visual_authorization(
        self,
        document_id: str,
        *,
        expected_document_fingerprint: str,
        analyzer: str,
        purpose: str,
        expires_at: str,
        confirmed: bool,
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("only the user can grant external visual analysis")
        if confirmed is not True:
            raise PermissionError("external visual authorization requires confirmation")
        document = self._require_active_document(document_id)
        if (
            str(expected_document_fingerprint).strip()
            != document.content_fingerprint
        ):
            raise RuntimeError("candidate document changed; reload and retry")
        normalized_analyzer = str(analyzer).strip()
        if normalized_analyzer not in self.available_external_visual_analyzers:
            raise ValueError("requested external visual analyzer is not configured")
        normalized_purpose = str(purpose).strip()
        if not normalized_purpose or len(normalized_purpose) > 500:
            raise ValueError("external visual authorization purpose is invalid")
        now = _utc_now()
        expiration = _parse_timestamp(expires_at, "external visual expiration")
        if not now < expiration <= now + timedelta(hours=24):
            raise ValueError("external visual authorization must expire within 24 hours")
        authorization = ExternalImageAnalysisAuthorization(
            authorization_id=f"source_document_image_authorization_{uuid4().hex}",
            document_id=document.document_id,
            analyzer=normalized_analyzer,
            purpose=normalized_purpose,
            granted_by="user",
            expires_at=expiration.isoformat(),
        )
        saved, _created = self.multimodal_repository.save_authorization(
            authorization,
            actor="user",
        )
        return self._authorization_payload(saved)

    def revoke_external_visual_authorization(
        self,
        document_id: str,
        authorization_id: str,
        *,
        confirmed: bool,
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("only the user can revoke external visual analysis")
        if confirmed is not True:
            raise PermissionError("external visual revocation requires confirmation")
        document = self._require_active_document(document_id)
        current = self.multimodal_repository.get_authorization(
            str(authorization_id).strip()
        )
        if current is None or current.document_id != document.document_id:
            raise ValueError(
                "external visual authorization does not belong to the document"
            )
        revoked = self.multimodal_repository.revoke_authorization(
            current.authorization_id,
            actor="user",
        )
        return self._authorization_payload(revoked)

    @staticmethod
    def _visual_selection(payload: dict[str, Any]) -> VisualAnalysisSelection:
        if set(payload) != {"pageIndex", "imageIndex", "boundingBox"}:
            raise ValueError("visual selection contains unknown or missing fields")
        box_payload = payload.get("boundingBox")
        if not isinstance(box_payload, dict) or set(box_payload) != {
            "x",
            "y",
            "width",
            "height",
            "imageWidth",
            "imageHeight",
        }:
            raise ValueError("visual selection bounding box is invalid")
        box = BoundingBox(
            x=float(box_payload["x"]),
            y=float(box_payload["y"]),
            width=float(box_payload["width"]),
            height=float(box_payload["height"]),
            image_width=int(box_payload["imageWidth"]),
            image_height=int(box_payload["imageHeight"]),
        )
        selection = VisualAnalysisSelection(
            page_index=int(payload["pageIndex"]),
            image_index=int(payload["imageIndex"]),
            bounding_box=box,
        )
        selection.validate()
        return selection

    def run_external_visual_analysis(
        self,
        document_id: str,
        *,
        expected_document_fingerprint: str,
        authorization_id: str,
        selections: Sequence[dict[str, Any]],
        actor: str = "user",
    ) -> dict[str, Any]:
        if actor != "user":
            raise PermissionError("only the user can run external visual analysis")
        document = self._require_active_document(document_id)
        if (
            str(expected_document_fingerprint).strip()
            != document.content_fingerprint
        ):
            raise RuntimeError("candidate document changed; reload and retry")
        if self.multimodal_ingestion is None:
            raise RuntimeError("external visual analysis provider is not configured")
        analyzer = self.multimodal_ingestion.visual_analyzer
        if analyzer is None or getattr(analyzer, "external", False) is not True:
            raise RuntimeError("external visual analysis provider is not configured")
        if not isinstance(selections, Sequence) or isinstance(
            selections, (str, bytes, bytearray)
        ):
            raise ValueError("visual selections must be an array")
        if not 1 <= len(selections) <= 100:
            raise ValueError("visual selections must contain between 1 and 100 regions")
        normalized: list[VisualAnalysisSelection] = []
        for payload in selections:
            if not isinstance(payload, dict):
                raise ValueError("each visual selection must be an object")
            normalized.append(self._visual_selection(dict(payload)))
        normalized_selections = tuple(normalized)
        normalized_authorization_id = str(authorization_id).strip()
        analyzer_id = str(getattr(analyzer, "provider_id", "")).strip()
        active_authorization = self.multimodal_repository.authorization_is_active(
            normalized_authorization_id,
            document_id=document.document_id,
            analyzer=analyzer_id,
        )
        if active_authorization is None:
            raise PermissionError(
                "external visual analysis requires an exact active document authorization"
            )
        result = self.multimodal_ingestion.ingest(
            Path(document.source_path),
            document_id=document.document_id,
            options=MultimodalIngestionOptions(
                enable_ocr=False,
                docx_embedded_image_ocr=False,
                enable_visual_analysis=True,
                external_visual_authorization_id=normalized_authorization_id,
                visual_selections=normalized_selections,
                enable_legacy_doc_conversion=(document.file_suffix == ".doc"),
            ),
            actor="user",
        )
        calls = int(result.provider_calls.get("visual", 0))
        if result.created and calls != len(normalized_selections):
            raise RuntimeError("external visual analyzer did not process every selected region")
        return {
            "selectedRegionCount": len(normalized_selections),
            "externalCallPerformed": calls > 0,
            "candidateFactCreated": False,
            "resumeEligible": False,
            "recruiterChatEligible": False,
        }


__all__ = [
    "CandidateDocumentMultimodalReviewService",
    "MULTIMODAL_WEB_CONTRACT_VERSION",
    "REVIEW_ACTIONS",
    "REVIEW_ITEM_TYPES",
]
