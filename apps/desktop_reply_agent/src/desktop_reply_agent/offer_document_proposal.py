from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable
from uuid import uuid4

from .offer_models import (
    OfferClaimType,
    OfferReviewStatus,
    OfferSourceType,
    OfferTermClaim,
    OfferVersionStatus,
    semantic_fingerprint,
    utc_now_iso,
)
from .privacy import redact_sensitive_text
from .source_document_models import SourceDocument, SourceDocumentSegment
from .source_document_repository import SourceDocumentRepository


OFFER_DOCUMENT_PROPOSAL_POLICY_VERSION = "offer_document_proposal_v1"
MAX_PROPOSAL_CLAIMS = 50
MAX_REFERENCED_SEGMENTS = 100
ALLOWED_PROPOSAL_KEYS = frozenset(
    {
        "term_code",
        "termCode",
        "value",
        "segment_id",
        "segmentId",
        "source_excerpt",
        "sourceExcerpt",
        "confidence",
        "normalization_note",
        "normalizationNote",
    }
)


def _normalized_excerpt(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip())


def _excerpt_is_grounded(excerpt: str, segment_text: str) -> bool:
    normalized_excerpt = _normalized_excerpt(excerpt)
    if not normalized_excerpt:
        return False
    candidates = (segment_text, redact_sensitive_text(segment_text))
    return any(
        excerpt.strip() in candidate
        or normalized_excerpt in _normalized_excerpt(candidate)
        for candidate in candidates
    )


@dataclass(frozen=True, slots=True)
class OfferDocumentClaimProposal:
    term_code: str
    value: Any
    segment_id: str
    source_excerpt: str
    confidence: int = 80
    normalization_note: str = ""

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "OfferDocumentClaimProposal":
        if not isinstance(payload, dict):
            raise ValueError("Offer文档条款提案必须是JSON对象")
        unknown = sorted(set(payload) - ALLOWED_PROPOSAL_KEYS)
        if unknown:
            raise ValueError("Offer文档条款提案包含不允许字段：" + "、".join(unknown))
        proposal = cls(
            term_code=str(payload.get("term_code", payload.get("termCode", ""))).strip(),
            value=payload.get("value"),
            segment_id=str(
                payload.get("segment_id", payload.get("segmentId", ""))
            ).strip(),
            source_excerpt=str(
                payload.get("source_excerpt", payload.get("sourceExcerpt", ""))
            ).strip(),
            confidence=int(payload.get("confidence", 80)),
            normalization_note=str(
                payload.get(
                    "normalization_note",
                    payload.get("normalizationNote", ""),
                )
            ).strip(),
        )
        proposal.validate()
        return proposal

    def validate(self) -> None:
        if not self.term_code:
            raise ValueError("Offer文档条款代码不能为空")
        if not self.segment_id:
            raise ValueError("Offer文档条款必须引用资料片段")
        if not self.source_excerpt or len(self.source_excerpt) > 1000:
            raise ValueError("Offer文档条款摘录必须在1到1000个字符之间")
        if not 0 <= self.confidence <= 100:
            raise ValueError("Offer文档条款可信度必须在0到100之间")
        if len(self.normalization_note) > 1000:
            raise ValueError("Offer文档条款规范化说明不能超过1000个字符")
        if isinstance(self.value, float) and not math.isfinite(self.value):
            raise ValueError("Offer文档条款值不能是NaN或Infinity")

    def semantic_payload(self) -> dict[str, Any]:
        self.validate()
        return {
            "termCode": self.term_code,
            "value": self.value,
            "segmentId": self.segment_id,
            "sourceExcerpt": self.source_excerpt,
            "confidence": self.confidence,
            "normalizationNote": self.normalization_note,
        }


class OfferDocumentProposalService:
    """Validate model proposals and persist unreviewed Offer claims atomically."""

    def __init__(self, database: Path | object) -> None:
        raw_path = getattr(database, "path", database)
        self.path = Path(raw_path)
        self.documents = SourceDocumentRepository(self.path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @staticmethod
    def _validate_document(
        document: SourceDocument | None,
        *,
        offer_version_id: str,
        document_fingerprint: str,
        actor: str,
    ) -> SourceDocument:
        if document is None:
            raise ValueError("Offer资料文档不存在")
        if document.document_kind != "offer":
            raise ValueError("当前资料不是Offer文档")
        if document.owner_type != "offer_version" or document.owner_id != offer_version_id:
            raise ValueError("Offer资料文档未绑定当前Offer版本")
        if document.extraction_status != "extracted":
            raise ValueError("Offer资料文档尚未成功提取文字")
        if not document.codex_access_granted:
            raise ValueError("当前Offer资料尚未授权智能分析读取")
        if document.content_fingerprint != document_fingerprint.strip():
            raise ValueError("Offer资料文档已变化，请重新读取上下文")
        return document

    @staticmethod
    def _validate_segments_and_build_claims(
        *,
        offer_version_id: str,
        document_id: str,
        segments: dict[str, SourceDocumentSegment],
        proposals: list[OfferDocumentClaimProposal],
        source_type: OfferSourceType,
    ) -> list[tuple[OfferTermClaim, OfferDocumentClaimProposal]]:
        built: list[tuple[OfferTermClaim, OfferDocumentClaimProposal]] = []
        for proposal in proposals:
            segment = segments.get(proposal.segment_id)
            if segment is None or segment.document_id != document_id:
                raise ValueError("Offer条款引用了不存在或跨文档的资料片段")
            if not _excerpt_is_grounded(proposal.source_excerpt, segment.text):
                raise ValueError("Offer条款摘录无法在引用片段中定位")
            source_reference = (
                f"document:{document_id}#segment:{proposal.segment_id}"
            )
            claim = OfferTermClaim(
                claim_id=f"offer_claim_{uuid4().hex}",
                offer_version_id=offer_version_id,
                term_code=proposal.term_code,
                value=proposal.value,
                claim_type=OfferClaimType.DOCUMENT_FACT,
                source_type=source_type,
                source_reference=source_reference,
                source_excerpt=proposal.source_excerpt,
                confidence=proposal.confidence,
                review_status=OfferReviewStatus.UNREVIEWED,
            ).with_content_hash()
            claim.validate()
            built.append((claim, proposal))
        return built

    def submit(
        self,
        *,
        offer_version_id: str,
        document_id: str,
        document_fingerprint: str,
        proposals: Iterable[dict[str, Any] | OfferDocumentClaimProposal],
        document_source_type: str = "offer_document",
        provider: str = "codex",
        model: str = "codex",
        actor: str = "codex",
    ) -> dict[str, Any]:
        normalized_version_id = offer_version_id.strip()
        normalized_document_id = document_id.strip()
        if not normalized_version_id or not normalized_document_id:
            raise ValueError("Offer版本及资料文档标识不能为空")
        normalized_provider = provider.strip()
        normalized_model = model.strip()
        if not normalized_provider or len(normalized_provider) > 80:
            raise ValueError("Offer文档分析供应方无效")
        if not normalized_model or len(normalized_model) > 160:
            raise ValueError("Offer文档分析模型无效")
        source_type = OfferSourceType(document_source_type)
        if source_type not in {
            OfferSourceType.OFFER_DOCUMENT,
            OfferSourceType.CONTRACT_DOCUMENT,
        }:
            raise ValueError("文档提案只能来自Offer文件或合同文件")

        parsed = [
            value
            if isinstance(value, OfferDocumentClaimProposal)
            else OfferDocumentClaimProposal.from_payload(value)
            for value in proposals
        ]
        if len(parsed) > MAX_PROPOSAL_CLAIMS:
            raise ValueError("Offer文档条款提案数量不能超过50条")
        referenced_ids = list(dict.fromkeys(item.segment_id for item in parsed))
        if len(referenced_ids) > MAX_REFERENCED_SEGMENTS:
            raise ValueError("Offer文档提案引用片段过多")

        output_fingerprint = semantic_fingerprint(
            [item.semantic_payload() for item in parsed]
        )
        now = utc_now_iso()
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                # Authorization, immutable content identity, source anchors and
                # all resulting writes share one SQLite transaction.  A user
                # revocation therefore linearizes either before this analysis
                # (and blocks it) or after the complete draft batch is stored.
                document_row = connection.execute(
                    "SELECT * FROM source_documents WHERE document_id = ?",
                    (normalized_document_id,),
                ).fetchone()
                document = self._validate_document(
                    self.documents._document_from_row(document_row)
                    if document_row is not None
                    else None,
                    offer_version_id=normalized_version_id,
                    document_fingerprint=document_fingerprint,
                    actor=actor,
                )
                version_row = connection.execute(
                    "SELECT status FROM offer_versions WHERE offer_version_id = ?",
                    (normalized_version_id,),
                ).fetchone()
                if version_row is None:
                    raise ValueError("Offer版本不存在")
                if str(version_row["status"]) != OfferVersionStatus.DRAFT.value:
                    raise ValueError("已确认或已取代的Offer版本不能接收文档提案")

                if referenced_ids:
                    placeholders = ",".join("?" for _ in referenced_ids)
                    segment_rows = connection.execute(
                        f"""
                        SELECT * FROM source_document_segments
                        WHERE document_id = ? AND segment_id IN ({placeholders})
                        ORDER BY ordinal, segment_id
                        """,
                        (normalized_document_id, *referenced_ids),
                    ).fetchall()
                    segment_list = [
                        self.documents._segment_from_row(row) for row in segment_rows
                    ]
                    if {item.segment_id for item in segment_list} != set(referenced_ids):
                        raise ValueError("Offer条款引用了不存在或跨文档的资料片段")
                else:
                    # A faithful model may abstain.  Bind that zero-fact result
                    # to a bounded sample of the analyzed document rather than
                    # forcing it to invent a claim.
                    segment_rows = connection.execute(
                        """
                        SELECT * FROM source_document_segments
                        WHERE document_id = ? ORDER BY ordinal, segment_id LIMIT ?
                        """,
                        (normalized_document_id, MAX_REFERENCED_SEGMENTS),
                    ).fetchall()
                    segment_list = [
                        self.documents._segment_from_row(row) for row in segment_rows
                    ]
                if not segment_list:
                    raise ValueError("Offer资料文档没有可分析片段")
                segment_map = {item.segment_id: item for item in segment_list}
                built = self._validate_segments_and_build_claims(
                    offer_version_id=normalized_version_id,
                    document_id=normalized_document_id,
                    segments=segment_map,
                    proposals=parsed,
                    source_type=source_type,
                )
                input_fingerprint = semantic_fingerprint(
                    {
                        "policyVersion": OFFER_DOCUMENT_PROPOSAL_POLICY_VERSION,
                        "offerVersionId": normalized_version_id,
                        "documentFingerprint": document.content_fingerprint,
                        "sourceType": source_type.value,
                        "segments": [
                            {
                                "segmentId": item.segment_id,
                                "textSha256": item.text_sha256,
                            }
                            for item in sorted(
                                segment_list,
                                key=lambda item: (item.ordinal, item.segment_id),
                            )
                        ],
                    }
                )

                existing = connection.execute(
                    """
                    SELECT result_json, status FROM document_analysis_runs
                    WHERE document_id = ? AND analysis_kind = 'offer_terms'
                      AND provider = ? AND model = ? AND input_fingerprint = ?
                      AND output_fingerprint = ?
                    """,
                    (
                        normalized_document_id,
                        normalized_provider,
                        normalized_model,
                        input_fingerprint,
                        output_fingerprint,
                    ),
                ).fetchone()
                if existing is not None:
                    result = dict(json.loads(str(existing["result_json"])))
                    result["idempotentReplay"] = True
                    result["created"] = False
                    return result

                claim_ids: list[str] = []
                for claim, proposal in built:
                    connection.execute(
                        """
                        INSERT INTO offer_term_claims(
                            claim_id, offer_version_id, term_code, value_json,
                            claim_type, source_type, source_reference, source_excerpt,
                            confidence, review_status, content_hash, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            claim.claim_id,
                            claim.offer_version_id,
                            claim.term_code,
                            json.dumps(claim.value, ensure_ascii=False, sort_keys=True),
                            claim.claim_type.value,
                            claim.source_type.value,
                            claim.source_reference,
                            claim.source_excerpt,
                            claim.confidence,
                            claim.review_status.value,
                            claim.content_hash,
                            claim.created_at,
                        ),
                    )
                    connection.execute(
                        """
                        INSERT INTO offer_claim_source_anchors(
                            claim_id, document_id, segment_id, excerpt_sha256, created_at
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            claim.claim_id,
                            normalized_document_id,
                            proposal.segment_id,
                            sha256(proposal.source_excerpt.encode("utf-8")).hexdigest(),
                            now,
                        ),
                    )
                    claim_ids.append(claim.claim_id)

                analysis_run_id = f"document_analysis_{uuid4().hex}"
                result = {
                    "analysisRunId": analysis_run_id,
                    "documentId": normalized_document_id,
                    "offerVersionId": normalized_version_id,
                    "claimIds": claim_ids,
                    "claimCount": len(claim_ids),
                    "status": (
                        "draft" if claim_ids else "no_grounded_facts"
                    ),
                    "inputFingerprint": input_fingerprint,
                    "outputFingerprint": output_fingerprint,
                    "reviewed": False,
                    "confirmed": False,
                    "created": True,
                    "idempotentReplay": False,
                    "liveExternalWritesEnabled": False,
                }
                connection.execute(
                    """
                    INSERT INTO document_analysis_runs(
                        analysis_run_id, document_id, analysis_kind, provider, model,
                        input_fingerprint, output_fingerprint, used_segment_ids_json,
                        result_json, status, created_at, updated_at
                    ) VALUES (?, ?, 'offer_terms', ?, ?, ?, ?, ?, ?, 'completed', ?, ?)
                    """,
                    (
                        analysis_run_id,
                        normalized_document_id,
                        normalized_provider,
                        normalized_model,
                        input_fingerprint,
                        output_fingerprint,
                        json.dumps(
                            [item.segment_id for item in segment_list],
                            ensure_ascii=False,
                        ),
                        json.dumps(result, ensure_ascii=False, sort_keys=True),
                        now,
                        now,
                    ),
                )
                return result
        finally:
            connection.close()
