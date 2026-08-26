from __future__ import annotations

from hashlib import md5
from types import SimpleNamespace

from desktop_reply_agent.company_research_source_matrix import ResearchCollectionRequest
from desktop_reply_agent.qichacha_labor_arbitration import (
    QichachaLaborArbitrationProvider,
    qichacha_token,
)


class _Response:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _Client:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def get(self, endpoint, *, headers, params):
        self.calls.append((endpoint, headers, params))
        return _Response(self.payloads.pop(0))


class _ResearchRepository:
    def __init__(self, entity):
        self.entity = entity

    def get_entity(self, entity_id):
        return self.entity if entity_id == self.entity.entity_id else None


class _Repository:
    def __init__(self, entity):
        self.research = _ResearchRepository(entity)

    def company_research_v2(self):
        return self.research


def _request() -> ResearchCollectionRequest:
    return ResearchCollectionRequest(
        run_id="run_qcc",
        entity_id="entity_qcc",
        opportunity_id="opportunity_qcc",
        provider_id="qichacha_labor_arbitration",
        source_kind="qichacha_labor_arbitration_api",
        source_category="official_regulatory",
        source_tier="secondary",
        dimension="legal_regulatory_risk",
        research_topic="legal_operational_regulatory_risk",
        query="verified company labor arbitration",
    )


def test_qichacha_token_uses_documented_uppercase_md5() -> None:
    expected = md5(b"app1700000000secret", usedforsecurity=False).hexdigest().upper()
    assert qichacha_token("app", "1700000000", "secret") == expected


def test_provider_queries_1133_and_1134_without_exposing_people() -> None:
    entity = SimpleNamespace(
        entity_id="entity_qcc",
        legal_name="本地测试企业有限公司",
        verification_status="verified",
    )
    client = _Client(
        [
            {
                "Status": "200",
                "Result": {
                    "VerifyResult": 1,
                    "Data": [
                        {
                            "CaseNo": "劳人仲案字测试号",
                            "Applicant": "不应进入摘要的申请人",
                            "Respondent": "本地测试企业有限公司",
                            "CaseReason": "劳动争议",
                            "PublishOrg": "测试仲裁机构",
                            "PublishDate": "2026-08-01",
                        }
                    ],
                },
            },
            {"Status": "200", "Result": {"VerifyResult": 0, "Data": []}},
        ]
    )
    provider = QichachaLaborArbitrationProvider(
        _Repository(entity),
        app_key="app",
        secret_key="secret",
        client=client,
        clock=lambda: 1_700_000_000,
    )

    result = provider.collect(_request())

    assert result.status == "completed"
    assert len(result.records) == 1
    assert "劳动争议" in result.records[0].summary
    assert "不应进入摘要的申请人" not in result.records[0].summary
    assert [call[0] for call in client.calls] == [
        "/LaborCourtAnnoCheck/GetList",
        "/LaborDeliveryNoticeCheck/GetList",
    ]
    expected_token = qichacha_token("app", "1700000000", "secret")
    assert all(call[1]["Token"] == expected_token for call in client.calls)
    assert all(call[2]["searchKey"] == entity.legal_name for call in client.calls)
    assert all("secret" not in str(call) for call in client.calls)


def test_provider_records_bounded_no_match_instead_of_claiming_no_history() -> None:
    entity = SimpleNamespace(
        entity_id="entity_qcc",
        legal_name="本地测试企业有限公司",
        verification_status="verified",
    )
    client = _Client(
        [
            {"Status": "200", "Result": {"VerifyResult": 0, "Data": []}},
            {"Status": "200", "Result": {"VerifyResult": 0, "Data": []}},
        ]
    )
    provider = QichachaLaborArbitrationProvider(
        _Repository(entity),
        app_key="app",
        secret_key="secret",
        client=client,
        clock=lambda: 1_700_000_000,
    )

    result = provider.collect(_request())

    assert result.status == "completed"
    assert len(result.records) == 1
    assert "不能证明企业从未发生劳动仲裁" in result.records[0].summary
