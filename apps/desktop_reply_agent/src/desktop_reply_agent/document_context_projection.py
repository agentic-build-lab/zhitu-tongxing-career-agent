from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable, Iterator

from .privacy import redact_sensitive_text
from .source_document_models import SourceDocument, SourceDocumentSegment
from .source_document_repository import SourceDocumentRepository


PROJECTION_POLICY_VERSION = "document_context_projection_v2"
MAX_CONTEXT_CHARACTERS = 40_000
MAX_CONTEXT_SEGMENTS = 100


DOCUMENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "currency": ("币种", "人民币", "cny", "rmb", "美元", "usd"),
    "base_salary_amount_minor": ("基本工资", "基础薪资", "月薪", "年薪", "薪资", "工资"),
    "base_salary_period": ("月薪", "年薪", "按月", "按年", "每月", "每年"),
    "guaranteed_salary_months": ("薪", "工资月数", "保障月数", "十三薪", "13薪", "十四薪", "14薪"),
    "annual_allowance_minor": ("津贴", "补贴", "餐补", "房补", "交通补助", "年度补助"),
    "signing_bonus_minor": ("签字费", "签约奖金", "入职奖金", "signing bonus"),
    "variable_bonus_min_minor": ("奖金", "绩效", "年终奖", "浮动奖金", "最低奖金"),
    "variable_bonus_max_minor": ("奖金", "绩效", "年终奖", "浮动奖金", "最高奖金"),
    "equity_annual_reference_minor": ("股权", "期权", "股票", "rsu"),
    "weekly_hours_min": ("工时", "工作时间", "每周", "小时"),
    "weekly_hours_max": ("工时", "工作时间", "每周", "小时", "加班"),
    "office_days_per_week": ("到岗", "坐班", "每周", "办公天数", "出勤"),
    "probation_salary_ratio_bps": ("试用期工资", "试用期薪资", "试用期比例"),
    "work_location": ("工作地点", "办公地点", "工作地址", "勤務地"),
    "work_mode": ("办公方式", "远程", "混合办公", "现场办公"),
    "contract_type": ("合同类型", "劳动合同", "聘用形式"),
    "reply_deadline": ("回复期限", "接受期限", "有效期", "截止日期", "deadline"),
    "probation_duration": ("试用期", "转正"),
    "noncompete_terms": ("竞业", "保密", "限制从业"),
    "role_scope": ("岗位职责", "工作职责", "职责范围", "工作内容"),
    "team_and_manager": ("团队", "汇报", "直属领导", "经理", "manager"),
    "promotion_path": ("晋升", "发展路径", "成长", "职级"),
    "project": ("项目", "背景", "目标", "职责", "难点", "成果"),
    "work_experience": ("工作经历", "实习经历", "任职", "职责", "业绩"),
    "education": ("教育", "学历", "学校", "专业", "学位"),
    "skills": ("技能", "技术栈", "工具", "框架", "语言"),
    "certificates": ("证书", "认证", "获奖", "荣誉"),
}


def _fingerprint(payload: object) -> str:
    material = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _validate_if_none_match(value: str) -> str:
    normalized = value.strip().casefold()
    if normalized and (
        len(normalized) != 64
        or any(character not in "0123456789abcdef" for character in normalized)
    ):
        raise ValueError("if_none_match 必须是 64 位十六进制指纹")
    return normalized


def _redacted(value: str) -> str:
    return redact_sensitive_text(value)


def _safe_locator(value: object) -> object:
    if isinstance(value, dict):
        result: dict[str, object] = {}
        forbidden_keys = {"path", "source_path", "file_path", "absolute_path"}
        for key, item in value.items():
            normalized_key = str(key).strip()
            if normalized_key.casefold() in forbidden_keys:
                continue
            result[normalized_key] = _safe_locator(item)
        return result
    if isinstance(value, list):
        return [_safe_locator(item) for item in value]
    if isinstance(value, str):
        return _redacted(value)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)


def _safe_manifest(document: SourceDocument) -> dict[str, Any]:
    document.validate()
    return {
        "documentId": document.document_id,
        "documentKind": document.document_kind,
        "ownerType": document.owner_type,
        "ownerId": document.owner_id,
        "displayName": _redacted(Path(document.display_name).name),
        "fileSuffix": document.file_suffix,
        "fileSha256": document.file_sha256,
        "textSha256": document.text_sha256,
        "byteSize": document.byte_size,
        "extractedCharacters": document.extracted_characters,
        "segmentCount": document.segment_count,
        "extractionMethod": document.extraction_method,
        "extractorVersion": document.extractor_version,
        "extractionStatus": document.extraction_status,
        "warnings": [_redacted(str(item)) for item in document.warnings],
        "contentFingerprint": document.content_fingerprint,
        "codexAccessGranted": True,
    }


def _query_tokens(query: str) -> list[str]:
    values = re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9][A-Za-z0-9_+.#-]{1,}", query)
    return list(dict.fromkeys(value.casefold() for value in values))


def _normalized_term_codes(term_codes: Iterable[str]) -> list[str]:
    normalized = list(
        dict.fromkeys(str(value).strip() for value in term_codes if str(value).strip())
    )
    unknown = sorted(set(normalized) - set(DOCUMENT_KEYWORDS))
    if unknown:
        raise ValueError("不支持的文档检索字段：" + "、".join(unknown))
    return normalized


def _search_keywords(query: str, term_codes: list[str]) -> list[str]:
    values = _query_tokens(query)
    for term_code in term_codes:
        values.extend(value.casefold() for value in DOCUMENT_KEYWORDS[term_code])
    return list(dict.fromkeys(value for value in values if value))


def _segment_score(segment: SourceDocumentSegment, keywords: list[str]) -> int:
    if not keywords:
        return 1
    text = f"{segment.heading}\n{segment.text}".casefold()
    score = 0
    for keyword in keywords:
        occurrences = text.count(keyword)
        if occurrences:
            score += occurrences * max(1, min(len(keyword), 12))
            if keyword in segment.heading.casefold():
                score += 8
    return score


class DocumentContextProjectionService:
    """Expose bounded, redacted document context after explicit user consent."""

    def __init__(self, repository: SourceDocumentRepository) -> None:
        self.repository = repository

    @contextmanager
    def _read_transaction(self) -> Iterator[sqlite3.Connection]:
        """Keep authorization and projected content on one SQLite snapshot."""

        connection = sqlite3.connect(self.repository.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA query_only = ON")
        try:
            # SQLite establishes the read snapshot at the first SELECT. A
            # concurrent revoke is therefore ordered before this snapshot and
            # denied, or after it and unable to change the snapshot halfway.
            connection.execute("BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _authorized_document(
        self,
        connection: sqlite3.Connection,
        document_id: str,
    ) -> SourceDocument:
        row = connection.execute(
            """
            SELECT document.* FROM source_documents AS document
            JOIN source_document_lifecycle_states AS lifecycle
              ON lifecycle.document_id = document.document_id
            WHERE document.document_id = ? AND lifecycle.status = 'active'
            """,
            (document_id.strip(),),
        ).fetchone()
        if row is None:
            raise ValueError("资料文档不存在")
        document = SourceDocumentRepository._document_from_row(row)
        if not document.codex_access_granted:
            raise PermissionError("该资料尚未获得用户明确授权，不能提供给 Codex")
        return document

    def _read_segments(
        self,
        connection: sqlite3.Connection,
        document_id: str,
    ) -> list[SourceDocumentSegment]:
        rows = connection.execute(
            """
            SELECT * FROM source_document_segments
            WHERE document_id = ? ORDER BY ordinal, segment_id
            """,
            (document_id.strip(),),
        ).fetchall()
        return [SourceDocumentRepository._segment_from_row(row) for row in rows]

    def list_authorized_documents(
        self,
        *,
        owner_type: str,
        owner_id: str,
        document_kind: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not owner_type.strip():
            raise ValueError("列出授权资料时必须限定归属类型")
        if owner_type.strip() != "none" and not owner_id.strip():
            raise ValueError("列出授权资料时必须限定归属标识")
        documents = self.repository.list_documents(
            owner_type=owner_type.strip(),
            owner_id=owner_id.strip(),
            document_kind=document_kind.strip(),
            codex_access_only=True,
            limit=limit,
        )
        return [_safe_manifest(document) for document in documents]

    def get_manifest(
        self,
        document_id: str,
        *,
        if_none_match: str = "",
    ) -> dict[str, Any]:
        expected = _validate_if_none_match(if_none_match)
        with self._read_transaction() as connection:
            document = self._authorized_document(connection, document_id)
            manifest = _safe_manifest(document)
            fingerprint = _fingerprint(
                {
                    "policyVersion": PROJECTION_POLICY_VERSION,
                    "manifest": manifest,
                }
            )
            if expected == fingerprint:
                response = {
                    "documentId": document.document_id,
                    "fingerprint": fingerprint,
                    "notModified": True,
                }
            else:
                response = {
                    "document": manifest,
                    "fingerprint": fingerprint,
                    "notModified": False,
                }
        return response

    def get_context(
        self,
        document_id: str,
        *,
        query: str = "",
        term_codes: Iterable[str] = (),
        max_chars: int = 12_000,
        if_none_match: str = "",
    ) -> dict[str, Any]:
        if isinstance(max_chars, bool) or not isinstance(max_chars, int):
            raise ValueError("max_chars 必须是整数")
        if not 1 <= max_chars <= MAX_CONTEXT_CHARACTERS:
            raise ValueError("max_chars 必须在 1 到 40000 之间")
        if len(query) > 2_000:
            raise ValueError("文档检索词不能超过 2000 个字符")

        normalized_codes = _normalized_term_codes(term_codes)
        keywords = _search_keywords(query, normalized_codes)
        expected = _validate_if_none_match(if_none_match)
        with self._read_transaction() as connection:
            document = self._authorized_document(connection, document_id)
            segments = self._read_segments(connection, document.document_id)
            scored = [
                (_segment_score(segment, keywords), segment)
                for segment in segments
            ]
            keyword_fallback_applied = False
            if keywords:
                matched = [item for item in scored if item[0] > 0]
                if matched:
                    scored = matched
                    scored.sort(
                        key=lambda item: (
                            -item[0],
                            item[1].ordinal,
                            item[1].segment_id,
                        )
                    )
                else:
                    # Search terms rank content; they must not make a real
                    # English or uncommon document appear to have no text.
                    keyword_fallback_applied = True
                    scored.sort(key=lambda item: (item[1].ordinal, item[1].segment_id))
            else:
                scored.sort(key=lambda item: (item[1].ordinal, item[1].segment_id))

            projected_segments: list[dict[str, Any]] = []
            returned_characters = 0
            redaction_applied = False
            for score, segment in scored[:MAX_CONTEXT_SEGMENTS]:
                safe_text = _redacted(segment.text)
                safe_heading = _redacted(segment.heading)
                redaction_applied = redaction_applied or safe_text != segment.text
                redaction_applied = redaction_applied or safe_heading != segment.heading
                remaining = max_chars - returned_characters
                if remaining <= 0:
                    break
                visible_text = safe_text[:remaining]
                if not visible_text:
                    continue
                projected_segments.append(
                    {
                        "segmentId": segment.segment_id,
                        "ordinal": segment.ordinal,
                        "locator": _safe_locator(segment.locator),
                        "heading": safe_heading,
                        "text": visible_text,
                        "textSha256": segment.text_sha256,
                        "characterCount": segment.character_count,
                        "returnedCharacterCount": len(visible_text),
                        "tokenEstimate": max(
                            1,
                            ceil(
                                segment.token_estimate
                                * len(visible_text)
                                / max(1, segment.character_count)
                            ),
                        ),
                        "tokenCountIsEstimated": True,
                        "truncated": len(visible_text) < len(safe_text),
                        "relevanceScore": score,
                    }
                )
                returned_characters += len(visible_text)

            fingerprint_material = {
                "policyVersion": PROJECTION_POLICY_VERSION,
                "documentContentFingerprint": document.content_fingerprint,
                "query": query.strip().casefold(),
                "termCodes": normalized_codes,
                "maxChars": max_chars,
                "keywordFallbackApplied": keyword_fallback_applied,
                "segments": [
                    {
                        "segmentId": item["segmentId"],
                        "textSha256": item["textSha256"],
                        "returnedTextSha256": sha256(
                            str(item["text"]).encode("utf-8")
                        ).hexdigest(),
                    }
                    for item in projected_segments
                ],
            }
            fingerprint = _fingerprint(fingerprint_material)
            estimated_tokens = sum(
                int(item["tokenEstimate"]) for item in projected_segments
            )
            analysis_usage = {
                "usedSegments": [
                    {
                        "segmentId": item["segmentId"],
                        "ordinal": item["ordinal"],
                        "locator": item["locator"],
                        "returnedCharacterCount": item["returnedCharacterCount"],
                        "estimatedTokens": item["tokenEstimate"],
                        "tokenCountIsEstimated": True,
                    }
                    for item in projected_segments
                ],
                "returnedCharacters": returned_characters,
                "estimatedTokens": estimated_tokens,
                "tokenCountIsEstimated": True,
                "cacheHit": expected == fingerprint,
                "estimatedTokensSaved": (
                    estimated_tokens if expected == fingerprint else 0
                ),
            }
            if expected == fingerprint:
                response = {
                    "documentId": document.document_id,
                    "fingerprint": fingerprint,
                    "notModified": True,
                }
            else:
                response = {
                    "document": _safe_manifest(document),
                    "query": _redacted(query.strip()),
                    "termCodes": normalized_codes,
                    "selectedSegmentCount": len(projected_segments),
                    "returnedCharacters": returned_characters,
                    "maxChars": max_chars,
                    "redactionApplied": redaction_applied,
                    "keywordFallbackApplied": keyword_fallback_applied,
                    "segments": projected_segments,
                    "analysisUsage": analysis_usage,
                    "fingerprint": fingerprint,
                    "notModified": False,
                }
        return response

    def project(self, document_id: str, **kwargs: Any) -> dict[str, Any]:
        """Compatibility alias for adapters that describe this as projection."""

        return self.get_context(document_id, **kwargs)
