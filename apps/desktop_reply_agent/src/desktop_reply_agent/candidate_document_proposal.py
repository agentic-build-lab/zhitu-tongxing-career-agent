from __future__ import annotations

from hashlib import sha256
import json
import sqlite3
from typing import Any

from .candidate_evidence import CandidateEvidenceService
from .career_models import (
    CANDIDATE_CLAIM_TYPES,
    CANDIDATE_CLAIM_USE_SCOPES,
    CANDIDATE_EVIDENCE_TYPES,
    CandidateEvidenceRecord,
    CandidateEvidenceStatus,
)
from .career_store import CareerRepository
from .source_document_models import (
    DocumentAnalysisRun,
    SourceDocument,
    SourceDocumentSegment,
    semantic_fingerprint,
    utc_now_iso,
)
from .source_document_repository import SourceDocumentRepository
from .privacy import redact_sensitive_text


CODEX_ACTOR = "codex"
CODEX_MODEL = "codex"
POLICY_VERSION = "candidate_document_proposal_v1"
MAX_RECORDS = 20
MAX_TOTAL_CLAIMS = 100
MAX_ANCHORS_PER_CLAIM = 5
MAX_TOTAL_ANCHORS = 200
MAX_PROPOSAL_CHARACTERS = 120_000

_ROOT_FIELDS = {"records"}
_RECORD_FIELDS = {
    "evidenceType",
    "title",
    "objective",
    "responsibilities",
    "technicalStack",
    "challenges",
    "actions",
    "verifiableResults",
    "retrospective",
    "claims",
}
_CLAIM_FIELDS = {
    "claimType",
    "statement",
    "canonicalName",
    "skills",
    "tags",
    "metrics",
    "useScopes",
    "sourceAnchors",
}
_ANCHOR_FIELDS = {"segmentId", "excerpt"}


def _exact_fields(value: dict[str, Any], expected: set[str], label: str) -> None:
    unknown = set(value) - expected
    missing = expected - set(value)
    if unknown:
        raise ValueError(f"{label}包含不允许的字段：{'、'.join(sorted(unknown))}")
    if missing:
        raise ValueError(f"{label}缺少字段：{'、'.join(sorted(missing))}")


def _text(
    value: object,
    label: str,
    *,
    maximum: int,
    required: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是字符串")
    normalized = value.strip()
    if required and not normalized:
        raise ValueError(f"{label}不能为空")
    if len(normalized) > maximum:
        raise ValueError(f"{label}不能超过{maximum}个字符")
    return normalized


def _strings(
    value: object,
    label: str,
    *,
    maximum_items: int,
    maximum_length: int,
) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{label}必须是字符串列表")
    if len(value) > maximum_items:
        raise ValueError(f"{label}不能超过{maximum_items}项")
    result: list[str] = []
    for raw in value:
        item = _text(raw, label, maximum=maximum_length)
        if item and item not in result:
            result.append(item)
    return result


def _proposal_size(proposal: dict[str, Any]) -> int:
    try:
        material = json.dumps(
            proposal,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("候选人资料提案必须是JSON兼容对象") from exc
    if len(material) > MAX_PROPOSAL_CHARACTERS:
        raise ValueError(
            f"候选人资料提案不能超过{MAX_PROPOSAL_CHARACTERS}个字符"
        )
    return len(material)


def _anchor_reference(
    document_id: str,
    segment_id: str,
    excerpt: str,
) -> str:
    return "candidate_source:" + semantic_fingerprint(
        {
            "documentId": document_id,
            "segmentId": segment_id,
            "excerpt": excerpt,
        }
    )


class CandidateDocumentProposalService:
    """Turn an authorized candidate document proposal into review-only drafts.

    The public write has no actor, status, source-kind, approval or confirmation
    arguments.  Those values are fixed locally, so an MCP/API adapter cannot
    promote model output by passing a more privileged value.
    """

    def __init__(
        self,
        career_repository: CareerRepository,
        source_repository: SourceDocumentRepository | None = None,
    ) -> None:
        self.career_repository = career_repository
        self.source_repository = source_repository or SourceDocumentRepository(
            career_repository
        )
        self.evidence_service = CandidateEvidenceService(career_repository)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.career_repository.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _authorized_document(
        self,
        document_id: str,
        *,
        profile_id: str,
        expected_document_fingerprint: str,
    ) -> SourceDocument:
        document = self.source_repository.get_document(document_id.strip())
        if document is None:
            raise ValueError("候选人资料文档不存在")
        if document.document_kind != "candidate":
            raise ValueError("只有candidate候选人资料可以生成能力证据草稿")
        if document.owner_type != "candidate_profile":
            raise ValueError("候选人资料必须归属于candidate_profile")
        if document.owner_id != (profile_id.strip() or "primary"):
            raise ValueError("候选人资料不属于当前候选人档案")
        if document.extraction_status != "extracted":
            raise ValueError("候选人资料尚未完成文字提取")
        if not document.codex_access_granted:
            raise PermissionError("用户尚未授权Codex读取该候选人资料")
        expected = expected_document_fingerprint.strip().casefold()
        if not expected or expected != document.content_fingerprint:
            raise RuntimeError("候选人资料指纹已变化，请重新读取后再提交提案")
        return document

    def _authorized_document_from_row(
        self,
        row: sqlite3.Row | None,
        *,
        profile_id: str,
        expected_document_fingerprint: str,
    ) -> SourceDocument:
        document = (
            self.source_repository._document_from_row(row)
            if row is not None
            else None
        )
        if document is None:
            raise ValueError("候选人资料文档不存在")
        if document.document_kind != "candidate":
            raise ValueError("只有candidate候选人资料可以生成能力证据草稿")
        if document.owner_type != "candidate_profile":
            raise ValueError("候选人资料必须归属于candidate_profile")
        if document.owner_id != (profile_id.strip() or "primary"):
            raise ValueError("候选人资料不属于当前候选人档案")
        if document.extraction_status != "extracted":
            raise ValueError("候选人资料尚未完成文字提取")
        if not document.codex_access_granted:
            raise PermissionError("用户尚未授权Codex读取该候选人资料")
        expected = expected_document_fingerprint.strip().casefold()
        if not expected or expected != document.content_fingerprint:
            raise RuntimeError("候选人资料指纹已变化，请重新读取后再提交提案")
        return document

    def _completed_payload_from_connection(
        self,
        connection: sqlite3.Connection,
        run: DocumentAnalysisRun,
        *,
        idempotent_replay: bool,
    ) -> dict[str, Any] | None:
        if run.status != "completed":
            return None
        evidence_ids = run.result.get("evidenceDraftIds", [])
        if not isinstance(evidence_ids, list):
            raise RuntimeError("已完成的候选人资料分析缺少证据草稿标识")
        records: list[dict[str, Any]] = []
        for raw_evidence_id in evidence_ids:
            evidence_id = str(raw_evidence_id).strip()
            record_row = connection.execute(
                "SELECT * FROM candidate_evidence_records WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
            if record_row is None:
                return None
            record = self.career_repository._candidate_evidence_record_from_row(
                record_row
            )
            claims = [
                self.career_repository._candidate_claim_from_row(row)
                for row in connection.execute(
                    "SELECT * FROM candidate_claims WHERE evidence_id = ? ORDER BY claim_id",
                    (evidence_id,),
                ).fetchall()
            ]
            records.append(
                self.evidence_service._aggregate_payload(record, claims)
            )
        return {
            "actor": run.provider,
            "analysisRun": run.to_dict(),
            "evidenceRecords": records,
            "idempotentReplay": idempotent_replay,
            "confirmationPerformed": False,
        }

    @staticmethod
    def _normalize_proposal(proposal: dict[str, Any]) -> list[dict[str, Any]]:
        if not isinstance(proposal, dict):
            raise ValueError("候选人资料提案必须是JSON对象")
        _proposal_size(proposal)
        _exact_fields(proposal, _ROOT_FIELDS, "候选人资料提案")
        raw_records = proposal["records"]
        if not isinstance(raw_records, list) or len(raw_records) > MAX_RECORDS:
            raise ValueError(f"候选人资料提案不能超过{MAX_RECORDS}条证据记录")

        records: list[dict[str, Any]] = []
        total_claims = 0
        total_anchors = 0
        for record_index, raw_record in enumerate(raw_records, start=1):
            if not isinstance(raw_record, dict):
                raise ValueError(f"第{record_index}条证据记录必须是JSON对象")
            _exact_fields(raw_record, _RECORD_FIELDS, f"第{record_index}条证据记录")
            evidence_type = _text(
                raw_record["evidenceType"],
                "证据类型",
                maximum=40,
                required=True,
            )
            if evidence_type not in CANDIDATE_EVIDENCE_TYPES:
                raise ValueError("候选人证据类型无效")
            raw_claims = raw_record["claims"]
            if not isinstance(raw_claims, list) or not raw_claims:
                raise ValueError("每条候选人证据至少需要一条原子声明")
            total_claims += len(raw_claims)
            if total_claims > MAX_TOTAL_CLAIMS:
                raise ValueError(
                    f"一次候选人资料提案不能超过{MAX_TOTAL_CLAIMS}条原子声明"
                )

            claims: list[dict[str, Any]] = []
            for claim_index, raw_claim in enumerate(raw_claims, start=1):
                if not isinstance(raw_claim, dict):
                    raise ValueError(
                        f"第{record_index}条证据的第{claim_index}条声明必须是JSON对象"
                    )
                _exact_fields(
                    raw_claim,
                    _CLAIM_FIELDS,
                    f"第{record_index}条证据的第{claim_index}条声明",
                )
                claim_type = _text(
                    raw_claim["claimType"],
                    "声明类型",
                    maximum=40,
                    required=True,
                )
                if claim_type not in CANDIDATE_CLAIM_TYPES:
                    raise ValueError("候选人声明类型无效")
                scopes = _strings(
                    raw_claim["useScopes"],
                    "声明使用范围",
                    maximum_items=len(CANDIDATE_CLAIM_USE_SCOPES),
                    maximum_length=50,
                )
                if not scopes or any(
                    scope not in CANDIDATE_CLAIM_USE_SCOPES for scope in scopes
                ):
                    raise ValueError("候选人声明使用范围无效")
                if "analysis" not in scopes:
                    scopes.insert(0, "analysis")

                raw_anchors = raw_claim["sourceAnchors"]
                if not isinstance(raw_anchors, list) or not 1 <= len(
                    raw_anchors
                ) <= MAX_ANCHORS_PER_CLAIM:
                    raise ValueError(
                        f"每条声明必须引用1到{MAX_ANCHORS_PER_CLAIM}个资料片段"
                    )
                total_anchors += len(raw_anchors)
                if total_anchors > MAX_TOTAL_ANCHORS:
                    raise ValueError(
                        f"一次候选人资料提案不能超过{MAX_TOTAL_ANCHORS}个来源锚点"
                    )
                anchors: list[dict[str, str]] = []
                seen_anchors: set[tuple[str, str]] = set()
                for raw_anchor in raw_anchors:
                    if not isinstance(raw_anchor, dict):
                        raise ValueError("资料来源锚点必须是JSON对象")
                    _exact_fields(raw_anchor, _ANCHOR_FIELDS, "资料来源锚点")
                    segment_id = _text(
                        raw_anchor["segmentId"],
                        "资料片段标识",
                        maximum=160,
                        required=True,
                    )
                    excerpt = _text(
                        raw_anchor["excerpt"],
                        "原文短摘录",
                        maximum=500,
                        required=True,
                    )
                    key = (segment_id, excerpt)
                    if key not in seen_anchors:
                        anchors.append(
                            {"segmentId": segment_id, "excerpt": excerpt}
                        )
                        seen_anchors.add(key)
                claims.append(
                    {
                        "claimType": claim_type,
                        "statement": _text(
                            raw_claim["statement"],
                            "候选人声明",
                            maximum=2000,
                            required=True,
                        ),
                        "canonicalName": _text(
                            raw_claim["canonicalName"],
                            "声明规范名称",
                            maximum=200,
                        ),
                        "skills": _strings(
                            raw_claim["skills"],
                            "声明技能",
                            maximum_items=100,
                            maximum_length=200,
                        ),
                        "tags": _strings(
                            raw_claim["tags"],
                            "声明标签",
                            maximum_items=100,
                            maximum_length=200,
                        ),
                        "metrics": _strings(
                            raw_claim["metrics"],
                            "声明量化指标",
                            maximum_items=50,
                            maximum_length=500,
                        ),
                        "useScopes": scopes,
                        "sourceAnchors": anchors,
                    }
                )

            records.append(
                {
                    "evidenceType": evidence_type,
                    "title": _text(
                        raw_record["title"],
                        "证据标题",
                        maximum=200,
                        required=True,
                    ),
                    "objective": _text(
                        raw_record["objective"],
                        "证据目标或背景",
                        maximum=2000,
                    ),
                    "responsibilities": _strings(
                        raw_record["responsibilities"],
                        "本人职责",
                        maximum_items=50,
                        maximum_length=1000,
                    ),
                    "technicalStack": _strings(
                        raw_record["technicalStack"],
                        "技术栈",
                        maximum_items=100,
                        maximum_length=200,
                    ),
                    "challenges": _strings(
                        raw_record["challenges"],
                        "项目难点",
                        maximum_items=50,
                        maximum_length=1000,
                    ),
                    "actions": _strings(
                        raw_record["actions"],
                        "关键行动",
                        maximum_items=50,
                        maximum_length=1000,
                    ),
                    "verifiableResults": _strings(
                        raw_record["verifiableResults"],
                        "可验证结果",
                        maximum_items=50,
                        maximum_length=1000,
                    ),
                    "retrospective": _text(
                        raw_record["retrospective"],
                        "证据复盘",
                        maximum=4000,
                    ),
                    "claims": claims,
                }
            )
        return records

    @staticmethod
    def _validate_anchors(
        document: SourceDocument,
        records: list[dict[str, Any]],
        segments: dict[str, SourceDocumentSegment],
    ) -> tuple[list[str], list[dict[str, str]]]:
        used_segment_ids: list[str] = []
        anchor_catalog: dict[str, dict[str, str]] = {}
        for record in records:
            for claim in record["claims"]:
                references: list[str] = []
                for anchor in claim["sourceAnchors"]:
                    segment_id = anchor["segmentId"]
                    segment = segments.get(segment_id)
                    if segment is None or segment.document_id != document.document_id:
                        raise ValueError("资料片段不存在或不属于当前候选人文档")
                    excerpt = anchor["excerpt"]
                    if (
                        excerpt not in segment.text
                        and excerpt not in redact_sensitive_text(segment.text)
                    ):
                        raise ValueError("原文短摘录与所引用资料片段不一致")
                    reference = _anchor_reference(
                        document.document_id,
                        segment_id,
                        excerpt,
                    )
                    references.append(reference)
                    anchor_catalog[reference] = {
                        "sourceReference": reference,
                        "segmentId": segment_id,
                        "excerpt": excerpt,
                        "excerptSha256": sha256(excerpt.encode("utf-8")).hexdigest(),
                    }
                    if segment_id not in used_segment_ids:
                        used_segment_ids.append(segment_id)
                claim["sourceReferences"] = references
        return used_segment_ids, list(anchor_catalog.values())

    @staticmethod
    def _draft_matches(
        aggregate: dict[str, Any],
        *,
        expected_record: dict[str, Any],
        expected_claims: list[dict[str, Any]],
    ) -> None:
        record = aggregate.get("record", {})
        record_fields = (
            "evidence_id",
            "profile_id",
            "evidence_type",
            "title",
            "objective",
            "responsibilities",
            "technical_stack",
            "challenges",
            "actions",
            "verifiable_results",
            "retrospective",
            "source_references",
            "source_kind",
        )
        if any(record.get(key) != expected_record.get(key) for key in record_fields):
            raise RuntimeError("幂等候选人证据标识已被其他内容占用")
        actual_claims = sorted(
            aggregate.get("claims", []),
            key=lambda item: str(item.get("claim_id", "")),
        )
        expected_claims = sorted(
            expected_claims,
            key=lambda item: str(item.get("claim_id", "")),
        )
        if len(actual_claims) != len(expected_claims):
            raise RuntimeError("幂等候选人证据的声明数量不一致")
        claim_fields = (
            "claim_id",
            "evidence_id",
            "claim_type",
            "statement",
            "canonical_name",
            "skills",
            "tags",
            "metrics",
            "source_reference",
            "use_scopes",
        )
        for actual, expected in zip(actual_claims, expected_claims, strict=True):
            if any(actual.get(key) != expected.get(key) for key in claim_fields):
                raise RuntimeError("幂等候选人声明标识已被其他内容占用")

    def _completed_payload(
        self,
        run: DocumentAnalysisRun,
        *,
        idempotent_replay: bool,
    ) -> dict[str, Any]:
        evidence_ids = run.result.get("evidenceDraftIds", [])
        if not isinstance(evidence_ids, list):
            raise RuntimeError("已完成的候选人资料分析缺少证据草稿标识")
        records: list[dict[str, Any]] = []
        for evidence_id in evidence_ids:
            records.append(self.evidence_service.get(str(evidence_id)))
        return {
            "actor": run.provider,
            "analysisRun": run.to_dict(),
            "evidenceRecords": records,
            "idempotentReplay": idempotent_replay,
            "confirmationPerformed": False,
        }

    def submit_model_proposal(
        self,
        *,
        document_id: str,
        expected_document_fingerprint: str,
        proposal: dict[str, Any],
        profile_id: str = "primary",
        provider: str,
        model: str,
    ) -> dict[str, Any]:
        normalized_provider = provider.strip().casefold()
        normalized_model = model.strip()
        if normalized_provider not in {"codex", "deepseek", "zhipu"}:
            raise ValueError("候选人资料提案供应方无效")
        if not normalized_model or len(normalized_model) > 160:
            raise ValueError("候选人资料提案模型无效")
        records = self._normalize_proposal(proposal)
        normalized_document_id = document_id.strip()
        normalized_profile_id = profile_id.strip() or "primary"
        segment_ids = list(
            dict.fromkeys(
                anchor["segmentId"]
                for record in records
                for claim in record["claims"]
                for anchor in claim["sourceAnchors"]
            )
        )
        if len(segment_ids) > 100:
            raise ValueError("一次候选人资料提案不能引用超过100个资料片段")

        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                # Authorization, anchor validation, evidence insertion and run
                # completion are one linearizable transaction.  Revocation can
                # no longer slip between a preflight check and a later write.
                document_row = connection.execute(
                    "SELECT * FROM source_documents WHERE document_id = ?",
                    (normalized_document_id,),
                ).fetchone()
                document = self._authorized_document_from_row(
                    document_row,
                    profile_id=normalized_profile_id,
                    expected_document_fingerprint=expected_document_fingerprint,
                )
                if segment_ids:
                    placeholders = ",".join("?" for _ in segment_ids)
                    segment_rows = connection.execute(
                        f"""
                        SELECT * FROM source_document_segments
                        WHERE document_id = ? AND segment_id IN ({placeholders})
                        ORDER BY ordinal, segment_id
                        """,
                        (normalized_document_id, *segment_ids),
                    ).fetchall()
                else:
                    segment_rows = connection.execute(
                        """
                        SELECT * FROM source_document_segments
                        WHERE document_id = ? ORDER BY ordinal, segment_id LIMIT 100
                        """,
                        (normalized_document_id,),
                    ).fetchall()
                ordered_segments = [
                    self.source_repository._segment_from_row(row)
                    for row in segment_rows
                ]
                if segment_ids and {
                    item.segment_id for item in ordered_segments
                } != set(segment_ids):
                    raise ValueError("资料片段不存在或不属于当前文档")
                if not ordered_segments:
                    raise ValueError("候选人资料文档没有可分析片段")
                segments = {item.segment_id: item for item in ordered_segments}
                used_segment_ids, anchor_catalog = self._validate_anchors(
                    document,
                    records,
                    segments,
                )
                if not used_segment_ids:
                    used_segment_ids = [item.segment_id for item in ordered_segments]

                output_fingerprint = semantic_fingerprint({"records": records})
                input_fingerprint = semantic_fingerprint(
                    {
                        "policyVersion": POLICY_VERSION,
                        "documentFingerprint": document.content_fingerprint,
                        "segments": [
                            {
                                "segmentId": item.segment_id,
                                "textSha256": item.text_sha256,
                            }
                            for item in ordered_segments
                            if item.segment_id in used_segment_ids
                        ],
                    }
                )
                run_key = semantic_fingerprint(
                    {
                        "documentId": document.document_id,
                        "inputFingerprint": input_fingerprint,
                        "outputFingerprint": output_fingerprint,
                        "actor": normalized_provider,
                        "model": normalized_model,
                    }
                )
                analysis_run_id = f"candidate_document_analysis_{run_key[:32]}"
                existing_run_row = connection.execute(
                    """
                    SELECT * FROM document_analysis_runs
                    WHERE document_id = ? AND analysis_kind = 'candidate_evidence'
                      AND provider = ? AND model = ? AND input_fingerprint = ?
                      AND output_fingerprint = ?
                    """,
                    (
                        document.document_id,
                        normalized_provider,
                        normalized_model,
                        input_fingerprint,
                        output_fingerprint,
                    ),
                ).fetchone()
                if existing_run_row is not None:
                    existing_run = self.source_repository._analysis_run_from_row(
                        existing_run_row
                    )
                    if existing_run.status == "failed":
                        raise RuntimeError(
                            "同一候选人资料提案已有失败记录，请检查后生成新提案"
                        )
                    cached = self._completed_payload_from_connection(
                        connection,
                        existing_run,
                        idempotent_replay=True,
                    )
                    if cached is not None:
                        return cached
                    # A user may delete a generated draft.  Explicitly
                    # resubmitting the same grounded proposal rematerializes it
                    # without leaving a broken analysis-run tombstone.
                    connection.execute(
                        "DELETE FROM document_analysis_runs WHERE analysis_run_id = ?",
                        (existing_run.analysis_run_id,),
                    )

                now = utc_now_iso()
                evidence_payloads: list[dict[str, Any]] = []
                evidence_ids: list[str] = []
                for record_index, record in enumerate(records):
                    evidence_digest = semantic_fingerprint(
                        {
                            "runKey": run_key,
                            "recordIndex": record_index,
                            "record": record,
                        }
                    )
                    evidence_id = f"candidate_evidence_{evidence_digest[:32]}"
                    source_references = list(
                        dict.fromkeys(
                            reference
                            for claim in record["claims"]
                            for reference in claim["sourceReferences"]
                        )
                    )
                    record_model = CandidateEvidenceRecord(
                        evidence_id=evidence_id,
                        profile_id=normalized_profile_id,
                        evidence_type=record["evidenceType"],
                        title=record["title"],
                        objective=record["objective"],
                        responsibilities=record["responsibilities"],
                        technical_stack=record["technicalStack"],
                        challenges=record["challenges"],
                        actions=record["actions"],
                        verifiable_results=record["verifiableResults"],
                        retrospective=record["retrospective"],
                        source_references=source_references,
                        source_kind="model_suggestion",
                        status=CandidateEvidenceStatus.DRAFT,
                        created_at=now,
                        updated_at=now,
                    )
                    claim_models = []
                    for claim_index, claim in enumerate(record["claims"]):
                        claim_digest = semantic_fingerprint(
                            {
                                "runKey": run_key,
                                "recordIndex": record_index,
                                "claimIndex": claim_index,
                                "claim": claim,
                            }
                        )
                        claim_models.append(
                            self.evidence_service._claim_from_input(
                                {
                                    "claim_id": f"candidate_claim_{claim_digest[:32]}",
                                    "claim_type": claim["claimType"],
                                    "statement": claim["statement"],
                                    "canonical_name": claim["canonicalName"],
                                    "skills": claim["skills"],
                                    "tags": claim["tags"],
                                    "metrics": claim["metrics"],
                                    "source_reference": ";".join(
                                        claim["sourceReferences"]
                                    ),
                                    "use_scopes": claim["useScopes"],
                                },
                                evidence_id=evidence_id,
                                now=now,
                            )
                        )
                    self.career_repository._validate_candidate_evidence_aggregate(
                        record_model,
                        claim_models,
                        required_status=CandidateEvidenceStatus.DRAFT,
                    )
                    aggregate = self.evidence_service._aggregate_payload(
                        record_model,
                        claim_models,
                    )
                    existing_record_row = connection.execute(
                        "SELECT * FROM candidate_evidence_records WHERE evidence_id = ?",
                        (evidence_id,),
                    ).fetchone()
                    if existing_record_row is None:
                        connection.execute(
                            """
                            INSERT INTO candidate_evidence_records(
                                evidence_id, profile_id, evidence_type, title, status,
                                version, payload_json, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, 'draft', 1, ?, ?, ?)
                            """,
                            (
                                evidence_id,
                                normalized_profile_id,
                                record_model.evidence_type,
                                record_model.title,
                                json.dumps(record_model.to_dict(), ensure_ascii=False),
                                now,
                                now,
                            ),
                        )
                        connection.executemany(
                            """
                            INSERT INTO candidate_claims(
                                claim_id, evidence_id, claim_type, statement, status,
                                version, payload_json, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, 'draft', 1, ?, ?, ?)
                            """,
                            [
                                (
                                    claim.claim_id,
                                    evidence_id,
                                    claim.claim_type,
                                    claim.statement,
                                    json.dumps(claim.to_dict(), ensure_ascii=False),
                                    now,
                                    now,
                                )
                                for claim in claim_models
                            ],
                        )
                    else:
                        stored_record = self.career_repository._candidate_evidence_record_from_row(
                            existing_record_row
                        )
                        stored_claims = [
                            self.career_repository._candidate_claim_from_row(row)
                            for row in connection.execute(
                                "SELECT * FROM candidate_claims WHERE evidence_id = ? ORDER BY claim_id",
                                (evidence_id,),
                            ).fetchall()
                        ]
                        stored = self.evidence_service._aggregate_payload(
                            stored_record,
                            stored_claims,
                        )
                        self._draft_matches(
                            stored,
                            expected_record=aggregate["record"],
                            expected_claims=aggregate["claims"],
                        )
                        aggregate = stored
                    evidence_ids.append(evidence_id)
                    evidence_payloads.append(aggregate)

                result = {
                    "actor": normalized_provider,
                    "model": normalized_model,
                    "policyVersion": POLICY_VERSION,
                    "documentFingerprint": document.content_fingerprint,
                    "proposalFingerprint": output_fingerprint,
                    "sourceKind": "model_suggestion",
                    "status": "draft" if evidence_ids else "no_grounded_facts",
                    "evidenceDraftIds": evidence_ids,
                    "sourceAnchors": anchor_catalog,
                    "confirmationPerformed": False,
                }
                completed = DocumentAnalysisRun(
                    analysis_run_id=analysis_run_id,
                    document_id=document.document_id,
                    analysis_kind="candidate_evidence",
                    provider=normalized_provider,
                    model=normalized_model,
                    input_fingerprint=input_fingerprint,
                    output_fingerprint=output_fingerprint,
                    used_segment_ids=used_segment_ids,
                    result=result,
                    status="completed",
                    created_at=now,
                    updated_at=now,
                )
                completed.validate()
                connection.execute(
                    """
                    INSERT INTO document_analysis_runs(
                        analysis_run_id, document_id, analysis_kind, provider, model,
                        input_fingerprint, output_fingerprint, used_segment_ids_json,
                        result_json, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?)
                    """,
                    (
                        completed.analysis_run_id,
                        completed.document_id,
                        completed.analysis_kind,
                        completed.provider,
                        completed.model,
                        completed.input_fingerprint,
                        completed.output_fingerprint,
                        json.dumps(completed.used_segment_ids, ensure_ascii=False),
                        json.dumps(result, ensure_ascii=False, sort_keys=True),
                        now,
                        now,
                    ),
                )
                return {
                    "actor": normalized_provider,
                    "analysisRun": completed.to_dict(),
                    "evidenceRecords": evidence_payloads,
                    "idempotentReplay": False,
                    "confirmationPerformed": False,
                }
        finally:
            connection.close()

    def submit_codex_proposal(
        self,
        *,
        document_id: str,
        expected_document_fingerprint: str,
        proposal: dict[str, Any],
        profile_id: str = "primary",
    ) -> dict[str, Any]:
        """Codex-safe wrapper with actor and model fixed by the local service."""

        return self.submit_model_proposal(
            document_id=document_id,
            expected_document_fingerprint=expected_document_fingerprint,
            proposal=proposal,
            profile_id=profile_id,
            provider=CODEX_ACTOR,
            model=CODEX_MODEL,
        )
