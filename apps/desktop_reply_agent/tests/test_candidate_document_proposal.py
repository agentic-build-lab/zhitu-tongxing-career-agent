from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import sqlite3

import pytest

from desktop_reply_agent.candidate_document_proposal import (
    MAX_RECORDS,
    CandidateDocumentProposalService,
)
from desktop_reply_agent.candidate_document_reasoner import (
    CareerCandidateDocumentReasoner,
)
from desktop_reply_agent.candidate_evidence import CandidateEvidenceService
from desktop_reply_agent.career_store import CareerRepository
from desktop_reply_agent.source_document_models import (
    SourceDocument,
    SourceDocumentSegment,
    semantic_fingerprint,
)
from desktop_reply_agent.source_document_repository import SourceDocumentRepository


def _saved_document(
    repository: SourceDocumentRepository,
    *,
    document_id: str = "candidate_doc_a",
    document_kind: str = "candidate",
    owner_type: str = "candidate_profile",
    owner_id: str = "primary",
    granted: bool = True,
    text: str = (
        "智能控制项目：本人负责使用Python设计闭环测试，并保留了可复现测试报告。"
    ),
) -> tuple[SourceDocument, SourceDocumentSegment]:
    segment = SourceDocumentSegment(
        segment_id=f"{document_id}_segment_1",
        document_id=document_id,
        ordinal=1,
        locator={"kind": "paragraph", "paragraph": 1},
        heading="智能控制项目",
        text=text,
    ).with_hashes()
    text_hash = sha256(segment.text.encode("utf-8")).hexdigest()
    file_hash = semantic_fingerprint(
        {"documentId": document_id, "text": segment.text}
    )
    document = SourceDocument(
        document_id=document_id,
        document_kind=document_kind,
        owner_type=owner_type,
        owner_id=owner_id,
        display_name=f"{document_id}.md",
        file_suffix=".md",
        source_path=f"C:/private/{document_id}.md",
        file_sha256=file_hash,
        text_sha256=text_hash,
        byte_size=len(segment.text.encode("utf-8")),
        extracted_characters=len(segment.text),
        segment_count=1,
        extraction_method="test",
        extractor_version="1",
        extraction_status="extracted",
        codex_access_granted=granted,
    )
    saved, segments, _created = repository.save_import(document, [segment])
    return saved, segments[0]


def _proposal(segment: SourceDocumentSegment) -> dict[str, object]:
    excerpt = "本人负责使用Python设计闭环测试"
    assert excerpt in segment.text
    return {
        "records": [
            {
                "evidenceType": "project",
                "title": "智能控制项目",
                "objective": "完成智能控制项目的闭环验证。",
                "responsibilities": ["设计闭环测试"],
                "technicalStack": ["Python", "控制算法"],
                "challenges": ["需要保证测试可复现"],
                "actions": ["设计并运行闭环测试"],
                "verifiableResults": ["保留可复现测试报告"],
                "retrospective": "后续可补充更多边界工况。",
                "claims": [
                    {
                        "claimType": "responsibility",
                        "statement": "本人负责使用Python设计闭环测试。",
                        "canonicalName": "闭环测试",
                        "skills": ["Python", "控制算法"],
                        "tags": ["项目"],
                        "metrics": [],
                        "useScopes": ["resume", "interview"],
                        "sourceAnchors": [
                            {
                                "segmentId": segment.segment_id,
                                "excerpt": excerpt,
                            }
                        ],
                    }
                ],
            }
        ]
    }


def _services(tmp_path):  # type: ignore[no-untyped-def]
    career_repository = CareerRepository(tmp_path / "career.sqlite3")
    source_repository = SourceDocumentRepository(career_repository)
    proposal_service = CandidateDocumentProposalService(
        career_repository,
        source_repository,
    )
    return career_repository, source_repository, proposal_service


def test_codex_proposal_creates_only_review_required_model_draft(tmp_path) -> None:
    career_repository, source_repository, service = _services(tmp_path)
    document, segment = _saved_document(source_repository)

    result = service.submit_codex_proposal(
        document_id=document.document_id,
        expected_document_fingerprint=document.content_fingerprint,
        proposal=_proposal(segment),
    )

    assert result["actor"] == "codex"
    assert result["confirmationPerformed"] is False
    assert result["idempotentReplay"] is False
    aggregate = result["evidenceRecords"][0]
    assert aggregate["record"]["status"] == "draft"
    assert aggregate["record"]["source_kind"] == "model_suggestion"
    assert aggregate["record"]["profile_id"] == "primary"
    assert aggregate["claims"][0]["status"] == "draft"
    assert aggregate["claims"][0]["use_scopes"] == [
        "analysis",
        "resume",
        "interview",
    ]
    assert aggregate["claims"][0]["source_reference"].startswith(
        "candidate_source:"
    )
    assert "C:/private" not in json.dumps(result, ensure_ascii=False)
    assert CandidateEvidenceService(career_repository).confirmed_snapshot()[
        "claimCount"
    ] == 0
    run = result["analysisRun"]
    assert run["provider"] == "codex"
    assert run["model"] == "codex"
    assert run["status"] == "completed"
    assert run["result"]["status"] == "draft"
    assert run["result"]["sourceKind"] == "model_suggestion"
    assert run["result"]["confirmationPerformed"] is False


def test_identical_codex_retry_is_idempotent(tmp_path) -> None:
    career_repository, source_repository, service = _services(tmp_path)
    document, segment = _saved_document(source_repository)
    request = {
        "document_id": document.document_id,
        "expected_document_fingerprint": document.content_fingerprint,
        "proposal": _proposal(segment),
    }

    first = service.submit_codex_proposal(**request)
    second = service.submit_codex_proposal(**request)

    assert first["analysisRun"]["analysis_run_id"] == second["analysisRun"][
        "analysis_run_id"
    ]
    assert first["evidenceRecords"][0]["record"]["evidence_id"] == second[
        "evidenceRecords"
    ][0]["record"]["evidence_id"]
    assert second["idempotentReplay"] is True
    assert len(CandidateEvidenceService(career_repository).list()) == 1
    with sqlite3.connect(career_repository.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM document_analysis_runs"
        ).fetchone()[0] == 1


def test_deleted_candidate_draft_can_be_rematerialized_without_broken_run(
    tmp_path,
) -> None:
    career_repository, source_repository, service = _services(tmp_path)
    document, segment = _saved_document(source_repository)
    request = {
        "document_id": document.document_id,
        "expected_document_fingerprint": document.content_fingerprint,
        "proposal": _proposal(segment),
    }
    first = service.submit_codex_proposal(**request)
    record = first["evidenceRecords"][0]["record"]
    assert CandidateEvidenceService(career_repository).delete(
        record["evidence_id"],
        expected_version=record["version"],
    )

    rebuilt = service.submit_codex_proposal(**request)

    assert rebuilt["evidenceRecords"][0]["record"]["evidence_id"] == record[
        "evidence_id"
    ]
    assert rebuilt["analysisRun"]["status"] == "completed"
    with sqlite3.connect(career_repository.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM document_analysis_runs"
        ).fetchone()[0] == 1


def test_candidate_multi_record_database_failure_rolls_back_everything(
    tmp_path,
) -> None:
    career_repository, source_repository, service = _services(tmp_path)
    document, segment = _saved_document(source_repository)
    proposal = _proposal(segment)
    second_record = deepcopy(proposal["records"][0])
    second_record["title"] = "故障注入第二条"
    proposal["records"].append(second_record)
    with sqlite3.connect(career_repository.path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_second_candidate_record
            BEFORE INSERT ON candidate_evidence_records
            WHEN NEW.title = '故障注入第二条'
            BEGIN
                SELECT RAISE(ABORT, 'injected candidate failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="injected candidate failure"):
        service.submit_codex_proposal(
            document_id=document.document_id,
            expected_document_fingerprint=document.content_fingerprint,
            proposal=proposal,
        )

    with sqlite3.connect(career_repository.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM candidate_evidence_records"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM candidate_claims"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM document_analysis_runs"
        ).fetchone()[0] == 0


def test_model_can_abstain_without_inventing_candidate_facts(tmp_path) -> None:
    career_repository, source_repository, service = _services(tmp_path)
    document, _segment = _saved_document(source_repository)

    result = service.submit_codex_proposal(
        document_id=document.document_id,
        expected_document_fingerprint=document.content_fingerprint,
        proposal={"records": []},
    )

    assert result["evidenceRecords"] == []
    assert result["analysisRun"]["result"]["status"] == "no_grounded_facts"
    assert CandidateEvidenceService(career_repository).list() == []


def test_education_proposal_does_not_require_invented_objective(tmp_path) -> None:
    _career_repository, source_repository, service = _services(tmp_path)
    document, segment = _saved_document(
        source_repository,
        text=(
            "教育经历：自动化专业，本科学历。"
            "智能控制项目：本人负责使用Python设计闭环测试。"
        ),
    )
    proposal = _proposal(segment)
    record = proposal["records"][0]
    record["evidenceType"] = "education"
    record["title"] = "自动化专业本科学历"
    record["objective"] = ""
    record["claims"][0]["claimType"] = "education"
    record["claims"][0]["statement"] = "自动化专业，本科学历。"
    record["claims"][0]["sourceAnchors"] = [
        {"segmentId": segment.segment_id, "excerpt": "自动化专业，本科学历"}
    ]

    result = service.submit_codex_proposal(
        document_id=document.document_id,
        expected_document_fingerprint=document.content_fingerprint,
        proposal=proposal,
    )

    assert result["evidenceRecords"][0]["record"]["objective"] == ""


def test_revocation_before_atomic_write_blocks_candidate_drafts(tmp_path) -> None:
    career_repository, source_repository, _service = _services(tmp_path)
    document, segment = _saved_document(source_repository)

    class RevokingService(CandidateDocumentProposalService):
        def _connect(self):  # type: ignore[no-untyped-def]
            source_repository.set_codex_access(document.document_id, False)
            return super()._connect()

    service = RevokingService(career_repository, source_repository)
    with pytest.raises(PermissionError, match="尚未授权"):
        service.submit_codex_proposal(
            document_id=document.document_id,
            expected_document_fingerprint=document.content_fingerprint,
            proposal=_proposal(segment),
        )
    assert CandidateEvidenceService(career_repository).list() == []
    with sqlite3.connect(career_repository.path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM document_analysis_runs"
        ).fetchone()[0] == 0


def test_codex_access_and_candidate_profile_ownership_are_mandatory(tmp_path) -> None:
    _career_repository, source_repository, service = _services(tmp_path)
    locked, segment = _saved_document(source_repository, granted=False)
    with pytest.raises(PermissionError, match="尚未授权"):
        service.submit_codex_proposal(
            document_id=locked.document_id,
            expected_document_fingerprint=locked.content_fingerprint,
            proposal=_proposal(segment),
        )

    unlocked = source_repository.set_codex_access(locked.document_id, True)
    with pytest.raises(ValueError, match="不属于当前候选人档案"):
        service.submit_codex_proposal(
            document_id=unlocked.document_id,
            expected_document_fingerprint=unlocked.content_fingerprint,
            proposal=_proposal(segment),
            profile_id="another_profile",
        )

    offer_document, offer_segment = _saved_document(
        source_repository,
        document_id="offer_doc",
        document_kind="offer",
        owner_type="offer_version",
        owner_id="offer_version_a",
    )
    with pytest.raises(ValueError, match="只有candidate"):
        service.submit_codex_proposal(
            document_id=offer_document.document_id,
            expected_document_fingerprint=offer_document.content_fingerprint,
            proposal=_proposal(offer_segment),
        )


def test_fingerprint_segment_ownership_and_exact_excerpt_are_verified(tmp_path) -> None:
    _career_repository, source_repository, service = _services(tmp_path)
    document, segment = _saved_document(source_repository)
    other_document, other_segment = _saved_document(
        source_repository,
        document_id="candidate_doc_b",
    )

    with pytest.raises(RuntimeError, match="指纹已变化"):
        service.submit_codex_proposal(
            document_id=document.document_id,
            expected_document_fingerprint="0" * 64,
            proposal=_proposal(segment),
        )

    cross_document = _proposal(segment)
    cross_document["records"][0]["claims"][0]["sourceAnchors"][0][
        "segmentId"
    ] = other_segment.segment_id
    with pytest.raises(ValueError, match="不存在或不属于当前文档"):
        service.submit_codex_proposal(
            document_id=document.document_id,
            expected_document_fingerprint=document.content_fingerprint,
            proposal=cross_document,
        )

    wrong_excerpt = _proposal(segment)
    wrong_excerpt["records"][0]["claims"][0]["sourceAnchors"][0][
        "excerpt"
    ] = "文档中不存在的个人成果"
    with pytest.raises(ValueError, match="短摘录.*不一致"):
        service.submit_codex_proposal(
            document_id=document.document_id,
            expected_document_fingerprint=document.content_fingerprint,
            proposal=wrong_excerpt,
        )
    assert other_document.document_id != document.document_id


def test_proposal_surface_forbids_privileged_fields_and_is_bounded(tmp_path) -> None:
    _career_repository, source_repository, service = _services(tmp_path)
    document, segment = _saved_document(source_repository)
    privileged = _proposal(segment)
    privileged["actor"] = "user"
    with pytest.raises(ValueError, match="不允许的字段.*actor"):
        service.submit_codex_proposal(
            document_id=document.document_id,
            expected_document_fingerprint=document.content_fingerprint,
            proposal=privileged,
        )

    oversized = _proposal(segment)
    oversized["records"] = [
        _proposal(segment)["records"][0] for _ in range(MAX_RECORDS + 1)
    ]
    with pytest.raises(ValueError, match=f"不能超过{MAX_RECORDS}"):
        service.submit_codex_proposal(
            document_id=document.document_id,
            expected_document_fingerprint=document.content_fingerprint,
            proposal=oversized,
        )


class _FakeModel:
    def __init__(self) -> None:
        self.provider = "deepseek"
        self.model = "deepseek-chat"
        self.calls = 0

    def selected_reasoner(self) -> dict[str, str]:
        return {"provider": self.provider, "model": self.model}

    def generate_structured(
        self,
        _system_prompt: str,
        _payload: dict[str, object],
    ) -> dict[str, object]:
        self.calls += 1
        return {"records": []}


def test_reasoner_rejects_provider_or_model_drift_before_call() -> None:
    model = _FakeModel()
    reasoner = CareerCandidateDocumentReasoner(model)

    with pytest.raises(RuntimeError, match="模型与当前配置不一致"):
        reasoner.propose_candidate_evidence(
            context={},
            request={},
            provider="zhipu",
            model="glm-4.7-flash",
        )

    assert model.calls == 0
    assert reasoner.propose_candidate_evidence(
        context={},
        request={},
        provider="deepseek",
        model="deepseek-chat",
    ) == {"records": []}
    assert model.calls == 1
