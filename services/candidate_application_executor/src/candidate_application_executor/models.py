from __future__ import annotations

from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import json


def canonical_hash(value: object) -> str:
    return sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def require_sha256(value: object, label: str) -> str:
    normalized = str(value).strip().lower()
    if len(normalized) != 64 or any(character not in "0123456789abcdef" for character in normalized):
        raise ValueError(f"{label}必须是64位SHA-256")
    return normalized


@dataclass(frozen=True, slots=True)
class ExecutionRequest:
    preview_id: str
    opportunity_id: str
    draft_id: str
    plugin_name: str
    plugin_version: str
    job_title: str
    company_name: str
    target_url: str
    allowed_domains: tuple[str, ...]
    attachment_path: str
    attachment_sha256: str
    approval_binding: dict[str, Any]
    approval_database_path: str
    access_control_database_path: str
    automation_control_database_path: str
    access_entry_point: str
    access_request_fingerprint: str
    task_prompt: str
    binding_hash: str
    expected_action_kind: str = "application"
    expected_outcome_text: str = ""
    max_steps: int = 35

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "ExecutionRequest":
        if payload.get("executionMode") != "preview_only":
            raise ValueError("执行器只接受 preview_only 请求")
        if payload.get("liveSubmitEnabled") is not False:
            raise ValueError("请求必须显式关闭真实提交")
        preview_id = require_sha256(payload.get("previewId"), "预览标识")
        plugin = payload.get("plugin")
        binding = payload.get("approvalBinding")
        attachment = payload.get("attachment")
        if not isinstance(plugin, dict) or not isinstance(binding, dict):
            raise ValueError("请求缺少插件或批准绑定")
        if not isinstance(attachment, dict):
            raise ValueError("请求缺少附件绑定")
        domains_value = plugin.get("allowed_domains")
        if not isinstance(domains_value, list) or not domains_value:
            raise ValueError("插件没有允许域名")
        domains = tuple(str(value).lower().strip().lstrip(".") for value in domains_value)
        if any(not value or "." not in value or "/" in value or ":" in value for value in domains):
            raise ValueError("插件允许域名无效")
        target_url = str(binding.get("targetUrl", "")).strip()
        parsed = urlparse(target_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not any(
            host == domain or host.endswith(f".{domain}") for domain in domains
        ):
            raise ValueError("目标网址不属于插件允许的HTTPS域名")
        task_prompt = str(payload.get("taskPrompt", "")).strip()
        if not task_prompt or len(task_prompt) > 60_000:
            raise ValueError("预填任务为空或过长")
        required_contract_terms = (
            "最终外部写入动作前必须停止",
            "不得发送消息",
            "不得提交申请",
            "不得领取邮箱验证码",
        )
        if not all(term in task_prompt for term in required_contract_terms):
            raise ValueError("预填任务缺少不可变安全约束")
        task_prompt_hash = require_sha256(
            binding.get("taskPromptSha256"),
            "预填任务哈希",
        )
        if not hmac_compare(
            task_prompt_hash,
            sha256(task_prompt.encode("utf-8")).hexdigest(),
        ):
            raise ValueError("预填任务内容与批准绑定不一致")
        job_title = str(binding.get("jobTitle", "")).strip()
        company_name = str(binding.get("companyName", "")).strip()
        if not job_title or not company_name:
            raise ValueError("执行请求缺少绑定的岗位名称或公司名称")
        expected_action_kind = str(
            binding.get("expectedActionKind", "application")
        ).strip()
        if expected_action_kind not in {"application", "hr_message"}:
            raise ValueError("执行请求的最终动作类型无效")
        expected_outcome_text = " ".join(
            str(payload.get("expectedOutcomeText", "")).split()
        )
        expected_outcome_hash = str(
            binding.get("expectedOutcomeTextSha256", "")
        ).strip()
        if expected_outcome_text:
            require_sha256(expected_outcome_hash, "预期结果文本哈希")
            if not hmac_compare(
                expected_outcome_hash,
                sha256(expected_outcome_text.encode("utf-8")).hexdigest(),
            ):
                raise ValueError("预期结果文本与批准绑定不一致")
        elif expected_outcome_hash:
            raise ValueError("没有预期结果文本时不能携带结果文本哈希")
        if expected_action_kind == "hr_message" and not expected_outcome_text:
            raise ValueError("HR消息执行请求必须绑定待发送文本")
        binding_hash = canonical_hash(binding)
        if not hmac_compare(preview_id, binding_hash):
            raise ValueError("预览标识与批准绑定不一致")
        approval_database_value = str(
            payload.get("approvalDatabasePath", "")
        ).strip()
        if not approval_database_value:
            raise ValueError("请求缺少可信审批数据库路径")
        approval_database_path = Path(approval_database_value).resolve()
        if approval_database_path.suffix.casefold() not in {".sqlite3", ".db"}:
            raise ValueError("可信审批数据库必须是SQLite文件")
        access_control_value = str(
            binding.get("accessControlDatabasePath", "")
        ).strip()
        automation_control_value = str(
            binding.get("automationControlDatabasePath", "")
        ).strip()
        access_entry_point = str(binding.get("accessEntryPoint", "")).strip()
        access_request_fingerprint = require_sha256(
            binding.get("accessRequestFingerprint"),
            "平台访问幂等指纹",
        )
        if not access_control_value or not automation_control_value:
            raise ValueError("BOSS执行请求缺少统一平台访问控制数据库绑定")
        access_control_database_path = Path(access_control_value).resolve()
        automation_control_database_path = Path(automation_control_value).resolve()
        if access_control_database_path != approval_database_path:
            raise ValueError("平台访问账本必须与可信审批数据库使用同一SQLite文件")
        if automation_control_database_path.parent != approval_database_path.parent:
            raise ValueError("自动化安全数据库必须与可信审批数据库位于同一目录")
        if automation_control_database_path.name != "candidate_automation.sqlite3":
            raise ValueError("自动化安全数据库文件名无效")
        if not access_entry_point.startswith("candidate_application_executor:"):
            raise ValueError("平台访问入口标识无效")

        attachment_path = str(attachment.get("path", "")).strip()
        attachment_hash = str(attachment.get("sha256", "")).strip().lower()
        binding_resume_hash = str(
            binding.get("resumeSha256", "")
        ).strip().lower()
        available = attachment.get("available") is True
        if available:
            path = Path(attachment_path).resolve(strict=True)
            if path.suffix.casefold() not in {".pdf", ".docx"}:
                raise ValueError("附件只允许PDF或DOCX")
            actual_hash = file_sha256(path)
            require_sha256(attachment_hash, "附件哈希")
            if not hmac_compare(actual_hash, attachment_hash):
                raise ValueError("附件内容与批准绑定不一致")
            if not hmac_compare(binding_resume_hash, attachment_hash):
                raise ValueError("附件哈希与执行批准绑定不一致")
            attachment_path = str(path)
        elif attachment_path or attachment_hash:
            raise ValueError("不可用附件不能携带路径或哈希")
        elif binding_resume_hash:
            raise ValueError("没有可用附件时不能携带简历批准哈希")
        return cls(
            preview_id=preview_id,
            opportunity_id=str(payload.get("opportunityId", "")).strip(),
            draft_id=str(payload.get("draftId", "")).strip(),
            plugin_name=str(plugin.get("name", "")).strip(),
            plugin_version=str(plugin.get("version", "")).strip(),
            job_title=job_title,
            company_name=company_name,
            target_url=target_url,
            allowed_domains=domains,
            attachment_path=attachment_path,
            attachment_sha256=attachment_hash,
            approval_binding=dict(binding),
            approval_database_path=str(approval_database_path),
            access_control_database_path=str(access_control_database_path),
            automation_control_database_path=str(automation_control_database_path),
            access_entry_point=access_entry_point,
            access_request_fingerprint=access_request_fingerprint,
            task_prompt=task_prompt,
            binding_hash=binding_hash,
            expected_action_kind=expected_action_kind,
            expected_outcome_text=expected_outcome_text,
            max_steps=max(5, min(int(payload.get("maxSteps", 35)), 50)),
        )

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


def hmac_compare(left: str, right: str) -> bool:
    import hmac

    return hmac.compare_digest(left, right)


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    request_preview_id: str
    binding_hash: str
    target_url: str
    current_url: str
    page_title: str
    page_snapshot_hash: str
    final_control_hash: str
    final_control: dict[str, Any]
    final_control_count: int
    ready_for_review: bool
    blockers: tuple[str, ...]
    blocked_action_attempts: tuple[dict[str, Any], ...] = ()
    agent_summary: str = ""
    execution_preview_id: str = ""
    live_submit_enabled: bool = False

    def to_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["blocked_action_attempts"] = list(self.blocked_action_attempts)
        payload["blockers"] = list(self.blockers)
        return payload
