from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest

from candidate_application_executor.models import ExecutionRequest, canonical_hash


def _payload(resume: Path | None = None) -> dict[str, object]:
    task_prompt = (
        "最终外部写入动作前必须停止。不得发送消息。不得提交申请。"
        "不得领取邮箱验证码。打开目标岗位并预填。"
    )
    approval_database_path = Path(
        "work/candidate_application_executor/test_approvals.sqlite3"
    ).resolve()
    binding = {
        "draftId": "draft_a",
        "draftVersion": 1,
        "draftContentHash": "1" * 64,
        "opportunityId": "job_a",
        "sourceFingerprint": "2" * 64,
        "profileFingerprint": "3" * 64,
        "analysisContextFingerprint": "4" * 64,
        "pluginName": "boss_jobs_candidate",
        "pluginVersion": "1.0.0",
        "targetUrl": "https://www.zhipin.com/job_detail/example.html",
        "jobTitle": "AI工程师",
        "companyName": "甲公司",
        "resumeSha256": "",
        "taskPromptSha256": sha256(task_prompt.encode("utf-8")).hexdigest(),
        "accessControlDatabasePath": str(approval_database_path),
        "automationControlDatabasePath": str(
            approval_database_path.parent / "candidate_automation.sqlite3"
        ),
        "accessEntryPoint": "candidate_application_executor:preview",
        "accessRequestFingerprint": "5" * 64,
    }
    attachment: dict[str, object] = {
        "available": False,
        "path": "",
        "sha256": "",
        "sizeBytes": 0,
        "blocker": "未提供附件",
    }
    if resume is not None:
        resume_hash = sha256(resume.read_bytes()).hexdigest()
        binding["resumeSha256"] = resume_hash
        attachment = {
            "available": True,
            "path": str(resume),
            "sha256": resume_hash,
            "sizeBytes": resume.stat().st_size,
            "blocker": "",
        }
    return {
        "previewId": canonical_hash(binding),
        "opportunityId": "job_a",
        "draftId": "draft_a",
        "plugin": {
            "name": "boss_jobs_candidate",
            "version": "1.0.0",
            "allowed_domains": ["zhipin.com"],
        },
        "attachment": attachment,
        "approvalBinding": binding,
        "approvalDatabasePath": str(approval_database_path),
        "taskPrompt": task_prompt,
        "executionMode": "preview_only",
        "liveSubmitEnabled": False,
    }


def test_request_validates_binding_domain_and_attachment(tmp_path) -> None:
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.7 resume")

    request = ExecutionRequest.from_payload(_payload(resume))

    assert request.plugin_name == "boss_jobs_candidate"
    assert request.attachment_path == str(resume.resolve())
    assert request.binding_hash == request.preview_id


def test_request_rejects_tampered_attachment(tmp_path) -> None:
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.7 resume")
    payload = _payload(resume)
    resume.write_bytes(b"tampered")

    with pytest.raises(ValueError, match="附件内容"):
        ExecutionRequest.from_payload(payload)


def test_request_rejects_cross_domain_target() -> None:
    payload = _payload()
    payload["approvalBinding"]["targetUrl"] = "https://evil.example/apply"
    payload["previewId"] = canonical_hash(payload["approvalBinding"])

    with pytest.raises(ValueError, match="不属于"):
        ExecutionRequest.from_payload(payload)


def test_request_rejects_missing_immutable_contract() -> None:
    payload = _payload()
    payload["taskPrompt"] = "请自动申请并提交"

    with pytest.raises(ValueError, match="不可变安全约束"):
        ExecutionRequest.from_payload(payload)


def test_request_rejects_tampered_prompt_even_when_safety_terms_remain() -> None:
    payload = _payload()
    payload["taskPrompt"] = f"{payload['taskPrompt']} 请填写伪造经历。"

    with pytest.raises(ValueError, match="预填任务内容"):
        ExecutionRequest.from_payload(payload)


def test_hr_message_request_requires_bound_outcome_text() -> None:
    payload = _payload()
    payload["approvalBinding"]["expectedActionKind"] = "hr_message"
    payload["approvalBinding"]["expectedOutcomeTextSha256"] = ""
    payload["previewId"] = canonical_hash(payload["approvalBinding"])

    with pytest.raises(ValueError, match="绑定待发送文本"):
        ExecutionRequest.from_payload(payload)


def test_hr_message_request_rejects_tampered_outcome_text() -> None:
    payload = _payload()
    payload["expectedOutcomeText"] = "您好，我有兴趣。"
    payload["approvalBinding"]["expectedActionKind"] = "hr_message"
    payload["approvalBinding"]["expectedOutcomeTextSha256"] = "f" * 64
    payload["previewId"] = canonical_hash(payload["approvalBinding"])

    with pytest.raises(ValueError, match="结果文本"):
        ExecutionRequest.from_payload(payload)
