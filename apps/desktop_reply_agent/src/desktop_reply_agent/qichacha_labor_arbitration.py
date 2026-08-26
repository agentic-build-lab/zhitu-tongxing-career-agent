from __future__ import annotations

from hashlib import md5, sha256
import json
import os
import time
from typing import Any, Callable

import httpx

from .company_research_source_matrix import (
    ProviderCollectionResult,
    ProviderEvidenceRecord,
    ResearchCollectionRequest,
)


QICHACHA_API_BASE_URL = "https://api.qichacha.com"
QICHACHA_LABOR_COURT_ENDPOINT = "/LaborCourtAnnoCheck/GetList"
QICHACHA_LABOR_DELIVERY_ENDPOINT = "/LaborDeliveryNoticeCheck/GetList"
QICHACHA_LABOR_COURT_DOC_URL = "https://openapi.qcc.com/dataApi/1133"
QICHACHA_LABOR_DELIVERY_DOC_URL = "https://openapi.qcc.com/dataApi/1134"


def qichacha_token(app_key: str, timespan: str, secret_key: str) -> str:
    """Return QCC's documented uppercase MD5 request token."""

    return md5(
        f"{app_key}{timespan}{secret_key}".encode("utf-8"),
        usedforsecurity=False,
    ).hexdigest().upper()


class QichachaLaborArbitrationProvider:
    """Explicit, paid QCC 1133/1134 adapter for one verified company entity."""

    provider_id = "qichacha_labor_arbitration"
    source_kinds = ("qichacha_labor_arbitration_api",)

    def __init__(
        self,
        career_repository,
        *,
        app_key: str,
        secret_key: str,
        client: httpx.Client | Any | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._app_key = app_key.strip()
        self._secret_key = secret_key.strip()
        if not self._app_key or not self._secret_key:
            raise ValueError("企查查 AppKey 和 SecretKey 必须同时配置")
        self._research_repository = career_repository.company_research_v2()
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=QICHACHA_API_BASE_URL,
            timeout=httpx.Timeout(timeout=30.0, connect=5.0),
            follow_redirects=False,
            headers={"Accept": "application/json"},
        )
        self._clock = clock

    @classmethod
    def from_environment(cls, career_repository, **kwargs):
        """Create only from explicit local environment variables; never log keys."""

        return cls(
            career_repository,
            app_key=os.getenv("QICHACHA_APP_KEY", ""),
            secret_key=os.getenv("QICHACHA_SECRET_KEY", ""),
            **kwargs,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _get(self, endpoint: str, company_name: str) -> dict[str, Any]:
        timespan = str(int(self._clock()))
        try:
            response = self._client.get(
                endpoint,
                headers={
                    "Token": qichacha_token(
                        self._app_key,
                        timespan,
                        self._secret_key,
                    ),
                    "Timespan": timespan,
                },
                params={
                    "key": self._app_key,
                    "searchKey": company_name,
                    "pageIndex": "1",
                    "pageSize": "20",
                },
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise RuntimeError("企查查劳动仲裁接口网络失败或超时") from exc
        if response.status_code != 200:
            raise RuntimeError(
                f"企查查劳动仲裁接口返回 HTTP {response.status_code}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("企查查劳动仲裁接口返回了无效 JSON") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("企查查劳动仲裁接口返回结构无效")
        if str(payload.get("Status", "")) != "200":
            status = str(payload.get("Status", "unknown"))[:30]
            raise RuntimeError(f"企查查劳动仲裁接口业务状态异常：{status}")
        result = payload.get("Result")
        if not isinstance(result, dict):
            raise RuntimeError("企查查劳动仲裁接口缺少 Result")
        return result

    @staticmethod
    def _records(result: dict[str, Any]) -> list[dict[str, Any]]:
        data = result.get("Data", [])
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    @staticmethod
    def _text(value: object, maximum: int = 300) -> str:
        return " ".join(str(value or "").split())[:maximum]

    def collect(
        self,
        request: ResearchCollectionRequest,
    ) -> ProviderCollectionResult:
        if request.source_kind != self.source_kinds[0]:
            return ProviderCollectionResult(
                status="blocked",
                error_code="unsupported_source_kind",
            )
        entity = self._research_repository.get_entity(request.entity_id)
        if entity is None or entity.verification_status != "verified":
            return ProviderCollectionResult(
                status="blocked",
                error_code="verified_company_identity_required",
            )
        try:
            court_result = self._get(
                QICHACHA_LABOR_COURT_ENDPOINT,
                entity.legal_name,
            )
            delivery_result = self._get(
                QICHACHA_LABOR_DELIVERY_ENDPOINT,
                entity.legal_name,
            )
        except RuntimeError:
            return ProviderCollectionResult(
                status="failed",
                error_code="qichacha_request_failed",
            )

        records: list[ProviderEvidenceRecord] = []
        for kind, items, doc_url in (
            ("开庭公告", self._records(court_result), QICHACHA_LABOR_COURT_DOC_URL),
            ("送达公告", self._records(delivery_result), QICHACHA_LABOR_DELIVERY_DOC_URL),
        ):
            for item in items:
                case_number = self._text(item.get("CaseNo"), 120)
                case_reason = self._text(item.get("CaseReason"), 160)
                publish_date = self._text(item.get("PublishDate"), 50)
                publish_org = self._text(item.get("PublishOrg"), 160)
                details = [
                    f"命中1条劳动仲裁{kind}",
                    f"案号：{case_number}" if case_number else "",
                    f"案由：{case_reason}" if case_reason else "",
                    f"日期：{publish_date}" if publish_date else "",
                    f"发布机构：{publish_org}" if publish_org else "",
                ]
                summary = "；".join(part for part in details if part)
                material = json.dumps(
                    item,
                    ensure_ascii=False,
                    sort_keys=True,
                )
                records.append(
                    ProviderEvidenceRecord(
                        source_url=doc_url,
                        source_title=f"企查查劳动仲裁{kind}核查",
                        summary=summary,
                        published_at=publish_date,
                        confidence=80,
                        stance="negative",
                        relation="supplementary",
                        criticality="critical",
                        content_hash=sha256(material.encode("utf-8")).hexdigest(),
                        excerpt=summary,
                    )
                )
        if not records:
            summary = (
                "本次通过企查查1133开庭公告与1134送达公告两个劳动仲裁专用接口，"
                "在各接口前20条范围内未返回记录；这只表示本次查询未命中，"
                "不能证明企业从未发生劳动仲裁。"
            )
            records.append(
                ProviderEvidenceRecord(
                    source_url=QICHACHA_LABOR_COURT_DOC_URL,
                    source_title="企查查劳动仲裁专用接口本次未命中",
                    summary=summary,
                    confidence=70,
                    stance="neutral",
                    relation="supplementary",
                    criticality="critical",
                    content_hash=sha256(
                        f"{entity.entity_id}|no_match|1133|1134".encode("utf-8")
                    ).hexdigest(),
                    excerpt=summary,
                )
            )
        return ProviderCollectionResult(
            status="completed",
            records=tuple(records),
        )
