from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from candidate_platform_plugins import PlatformPluginRegistry

from desktop_reply_agent.candidate_automation_store import CandidateAutomationStore
from desktop_reply_agent.candidate_web_projection import CandidateWebProjection
from desktop_reply_agent.career_models import CandidateProfile, JobOpportunity
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.source_document_models import (
    SourceDocument,
    SourceDocumentSegment,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


NOW = "2026-08-01T08:00:00+08:00"


def _sha(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _scale_repository(tmp_path: Path) -> CareerRepository:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    repository.save_profile(
        CandidateProfile(
            display_name="性能验收候选人",
            target_roles=["AI Agent 工程师"],
            skills=["Python", "RAG", "Agent"],
            projects="完成过可复现的本地智能体项目。",
        )
    )
    jd = (
        "负责企业 AI Agent、RAG 检索、评测、部署和可观测建设；"
        "要求熟悉 Python、SQL、Docker，并能与业务团队协作。"
    ) * 4
    for index in range(200):
        repository.upsert_opportunity(
            JobOpportunity(
                f"job_scale_{index:03d}",
                company_name=f"规模企业 {index % 25:02d}",
                job_title=f"AI Agent 工程师 {index:03d}",
                city="上海",
                salary_text="20-35K·14薪",
                jd_text=jd,
                source="scale_fixture",
                source_url=f"https://example.com/jobs/{index:03d}",
                next_action="按需打开岗位决策档案",
            )
        )

    document_repository = SourceDocumentRepository(repository)
    for index in range(100):
        text = f"候选人资料 {index:03d}：Python、RAG 与 Agent 项目摘要。"
        document = SourceDocument(
            document_id=f"candidate_document_scale_{index:03d}",
            document_kind="candidate",
            owner_type="candidate_profile",
            owner_id="primary",
            display_name=f"候选人资料 {index:03d}.txt",
            file_suffix=".txt",
            source_path=(
                rf"C:\Users\candidate\private\candidate_document_{index:03d}.txt"
            ),
            file_sha256=_sha(f"file-{index}"),
            text_sha256=_sha(text),
            byte_size=len(text.encode("utf-8")),
            extracted_characters=len(text),
            segment_count=1,
            extraction_method="plain_text",
            extractor_version="scale_fixture_v1",
            extraction_status="extracted",
            warnings=[
                rf"C:\Users\candidate\private\warning_{index:03d}.log"
            ],
            created_at=NOW,
            updated_at=NOW,
        )
        segment = SourceDocumentSegment(
            segment_id=f"candidate_segment_scale_{index:03d}",
            document_id=document.document_id,
            ordinal=1,
            locator={"kind": "paragraph", "index": 1},
            text=text,
            created_at=NOW,
        ).with_hashes()
        document_repository.save_import(document, [segment])
    return repository


def test_workspace_scale_snapshot_is_bounded_fast_and_path_safe(tmp_path: Path) -> None:
    repository = _scale_repository(tmp_path)
    projection = CandidateWebProjection(
        repository,
        CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3"),
        PlatformPluginRegistry(
            builtin_directory=tmp_path / "builtin_plugins",
            community_directory=tmp_path / "community_plugins",
        ),
    )

    started = perf_counter()
    snapshot = projection.snapshot()
    elapsed = perf_counter() - started
    serialized = json.dumps(
        snapshot,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")

    contract = snapshot["snapshotContract"]
    jobs = contract["collections"]["opportunities"]
    documents = contract["collections"]["candidateDocuments"]
    assert contract["contractVersion"] == "candidate_workspace_summary_v2"
    assert contract["mode"] == "bounded_summary_with_lazy_details"
    assert contract["truncated"] is True
    assert contract["privateLocalPathsIncluded"] is False
    assert contract["externalWrite"] is False
    assert jobs == {
        "totalCount": 200,
        "returnedCount": 30,
        "limit": 30,
        "truncated": True,
        "totalCountExact": True,
        "selection": "most_recent_first",
        "detailEndpoint": "/api/jobs/query",
        "detailMethod": "POST",
    }
    assert documents["totalCount"] == 100
    assert documents["returnedCount"] == 30
    assert documents["truncated"] is True
    assert documents["totalCountExact"] is True
    assert len(snapshot["opportunities"]) == 30
    assert all(item["scoreState"] == "deferred" for item in snapshot["opportunities"])
    assert all(item["assessment"] is None for item in snapshot["opportunities"])
    assert len(snapshot["candidateDocuments"]) == 30
    assert all(item["detail_deferred"] is True for item in snapshot["candidateDocuments"])
    assert all("source_path" not in item for item in snapshot["candidateDocuments"])
    assert len(serialized) <= projection.TARGET_PAYLOAD_BYTES
    assert elapsed < 3.0
    assert b"C:\\\\Users\\\\candidate" not in serialized
    assert b"source_path" not in serialized
    assert "Python、RAG 与 Agent 项目摘要" not in serialized.decode("utf-8")


def test_workspace_contract_preserves_existing_lazy_resource_routes(tmp_path: Path) -> None:
    repository = CareerRepository(tmp_path / "career.sqlite3")
    snapshot = CandidateWebProjection(
        repository,
        CandidateAutomationStore(tmp_path / "candidate_automation.sqlite3"),
        PlatformPluginRegistry(
            builtin_directory=tmp_path / "builtin_plugins",
            community_directory=tmp_path / "community_plugins",
        ),
    ).snapshot()

    lazy = snapshot["snapshotContract"]["lazyResources"]
    assert lazy["companyProfiles"] == {
        "includedInSnapshot": False,
        "method": "POST",
        "endpointTemplate": "/api/jobs/{opportunityId}/company-360-workspace",
    }
    assert lazy["documentDetails"]["includedInSnapshot"] is False
    assert lazy["documentDetails"]["method"] == "GET"
    assert lazy["documentDetails"]["endpointTemplate"] == (
        "/api/documents/{documentId}/multimodal-review"
    )
    assert lazy["decisionDossiers"] == {
        "includedInSnapshot": False,
        "method": "POST",
        "endpointTemplate": "/api/jobs/{opportunityId}/decision-workspace",
    }
    for metadata in snapshot["snapshotContract"]["collections"].values():
        assert metadata["returnedCount"] <= metadata["limit"]
        assert metadata["truncated"] == (
            metadata["totalCount"] > metadata["returnedCount"]
            or not metadata["totalCountExact"]
        )
