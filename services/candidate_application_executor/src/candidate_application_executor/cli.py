from __future__ import annotations

from pathlib import Path
import argparse
import asyncio
import json
import os
import time

from candidate_platform_plugins import (
    BrowserProfileInUse,
    ExecutionApprovalGrant,
    PlatformAccessBlocked,
    PlatformAccessControlStore,
    PlatformExecutionApprovalStore,
    read_boss_automation_policy,
    reserve_browser_profile,
)

from .browser_use_runner import BrowserUsePreviewRunner
from .browser_contract import resolve_owner_login_profile_directory
from .models import ExecutionRequest
from .safety import classify_external_action


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="候选人申请隔离网页执行器")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate-request", help="离线校验预填请求")
    validate.add_argument("request_file", type=Path)
    preview = commands.add_parser(
        "run-preview",
        help="运行网页预填并停在最终动作前；不会提交或发送",
    )
    preview.add_argument("request_file", type=Path)
    preview.add_argument("--output", type=Path, required=True)
    preview.add_argument("--profile-directory", type=Path)
    preview.add_argument("--approval-database", type=Path)
    reviewed = commands.add_parser(
        "run-review-session",
        help="运行预填、等待桌面可信审批，并在同一页面会话中最多提交一次",
    )
    reviewed.add_argument("request_file", type=Path)
    reviewed.add_argument("--output", type=Path, required=True)
    reviewed.add_argument("--profile-directory", type=Path)
    reviewed.add_argument("--approval-database", type=Path)
    reviewed.add_argument("--approval-timeout-seconds", type=int, default=43_200)
    automatic = commands.add_parser(
        "run-auto",
        help="在有效的当天限额授权内自动预填并执行一次最终动作",
    )
    automatic.add_argument("request_file", type=Path)
    automatic.add_argument("--output", type=Path, required=True)
    automatic.add_argument("--profile-directory", type=Path)
    automatic.add_argument("--approval-database", type=Path)
    return parser


def _load_request(path: Path) -> ExecutionRequest:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("执行请求根节点必须是对象")
    return ExecutionRequest.from_payload(payload)


def _result_payload(
    prepared,  # type: ignore[no-untyped-def]
    *,
    approval_database: Path,
    grant_file: Path,
) -> dict[str, object]:
    return {
        **prepared.result.to_payload(),
        "approvalDatabasePath": str(approval_database),
        "grantFile": str(grant_file),
    }


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


async def _run_preview_with_reserved_profile(
    args: argparse.Namespace,
    request: ExecutionRequest,
    *,
    profile_directory: Path,
    wait_for_approval: bool,
    use_automation_campaign: bool,
) -> int:
    approval_database = args.approval_database or Path(request.approval_database_path)
    approval_store = PlatformExecutionApprovalStore(approval_database)
    if wait_for_approval or use_automation_campaign:
        interlock = approval_store.external_write_status()
        if interlock["globalExternalWritesEnabled"] is not True:
            blocked_payload = {
                "status": "blocked",
                "reason": "真实外部写入总锁已关闭，执行器未启动浏览器写入会话",
                "globalExternalWritesEnabled": False,
                "callerCanPerformExternalWrites": False,
            }
            _write_json(args.output, blocked_payload)
            print(json.dumps(blocked_payload, ensure_ascii=False, indent=2))
            return 8
    runner = BrowserUsePreviewRunner(
        profile_directory=profile_directory,
        approval_store=approval_store,
    )
    prepared = await runner.run_preview(request)
    grant_file = approval_database.parent / (
        f"execution_{prepared.result.execution_preview_id}.grant.json"
    )
    payload = _result_payload(
        prepared,
        approval_database=approval_database,
        grant_file=grant_file,
    )
    _write_json(args.output, payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if use_automation_campaign and prepared.result.ready_for_review:
        final_control = prepared.result.final_control
        action_kind = classify_external_action(
            label=str(final_control.get("label", "")),
            attributes=(
                dict(final_control.get("attributes", {}))
                if isinstance(final_control.get("attributes"), dict)
                else {}
            ),
        )
        if action_kind != request.expected_action_kind:
            blocked_payload = {
                **payload,
                "automation": {
                    "status": "blocked",
                    "reason": "页面最终动作类型与请求绑定不一致",
                    "actionKind": action_kind,
                    "expectedActionKind": request.expected_action_kind,
                },
            }
            _write_json(args.output, blocked_payload)
            await prepared.browser_session.stop()
            return 6
        try:
            grant = runner.approval_store.approve_from_automation_campaign(
                prepared.result.execution_preview_id,
                plugin_name=request.plugin_name,
                job_title=request.job_title,
                action_kind=action_kind,
                campaign_id=str(
                    request.approval_binding.get("automationCampaignId", "")
                ),
            )
            outcome = await runner.submit_once(prepared, grant)
            final_payload = {
                **payload,
                "automation": {
                    "actionKind": action_kind,
                    "authorizationMode": "automation_campaign",
                },
                "submission": outcome,
            }
            _write_json(args.output, final_payload)
            print(json.dumps(outcome, ensure_ascii=False, indent=2))
            return 0 if outcome["status"] == "succeeded" else 4
        except (PermissionError, ValueError) as exc:
            blocked_payload = {
                **payload,
                "automation": {
                    "status": "blocked",
                    "reason": str(exc),
                    "actionKind": action_kind,
                },
            }
            _write_json(args.output, blocked_payload)
            return 6
        finally:
            await prepared.browser_session.stop()
    if not wait_for_approval or not prepared.result.ready_for_review:
        await prepared.browser_session.stop()
        return 0 if prepared.result.ready_for_review else 3

    timeout_seconds = max(
        30,
        min(int(args.approval_timeout_seconds), 24 * 60 * 60),
    )
    deadline = time.monotonic() + timeout_seconds
    try:
        while time.monotonic() < deadline:
            if grant_file.exists():
                grant_payload = json.loads(grant_file.read_text(encoding="utf-8"))
                grant_file.unlink(missing_ok=True)
                if not isinstance(grant_payload, dict):
                    raise ValueError("桌面审批凭证格式无效")
                grant = ExecutionApprovalGrant(
                    execution_preview_id=str(
                        grant_payload.get("executionPreviewId", "")
                    ),
                    token=str(grant_payload.get("token", "")),
                    expires_at=str(grant_payload.get("expiresAt", "")),
                    binding_hash=str(grant_payload.get("bindingHash", "")),
                    page_snapshot_hash=str(
                        grant_payload.get("pageSnapshotHash", "")
                    ),
                    final_control_hash=str(
                        grant_payload.get("finalControlHash", "")
                    ),
                )
                outcome = await runner.submit_once(prepared, grant)
                final_payload = {**payload, "submission": outcome}
                _write_json(args.output, final_payload)
                print(json.dumps(outcome, ensure_ascii=False, indent=2))
                return 0 if outcome["status"] == "succeeded" else 4
            await asyncio.sleep(1)
        timeout_payload = {
            **payload,
            "submission": {
                "status": "approval_timeout",
                "nextStep": "审批超时，页面会话已关闭；必须重新生成预览",
            },
        }
        _write_json(args.output, timeout_payload)
        return 5
    finally:
        await prepared.browser_session.stop()


async def _run_preview(
    args: argparse.Namespace,
    request: ExecutionRequest,
    *,
    wait_for_approval: bool,
    use_automation_campaign: bool,
) -> int:
    try:
        profile_directory = resolve_owner_login_profile_directory(
            args.profile_directory
        )
    except ValueError as exc:
        payload = {
            "status": "blocked",
            "reason": str(exc),
            "reasonCode": "project_browser_profile_mismatch",
            "externalWritePerformed": False,
        }
        _write_json(args.output, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 7
    access_store = PlatformAccessControlStore(
        Path(request.access_control_database_path)
    )
    external_write_intent = bool(wait_for_approval or use_automation_campaign)
    policy = read_boss_automation_policy(
        Path(request.automation_control_database_path)
    )
    if policy.get("allowed") is not True:
        record = access_store.record_blocked_access(
            entry_point=request.access_entry_point,
            operation_kind=request.expected_action_kind,
            reason_code=str(policy.get("reasonCode", "policy_blocked")),
            reason_detail=str(policy.get("reason", "平台访问策略失败关闭")),
            request_fingerprint=request.access_request_fingerprint,
            external_write_intent=external_write_intent,
        )
        payload = {
            "status": "blocked",
            "reason": str(policy.get("reason", "平台访问策略失败关闭")),
            "accessId": record["accessId"],
            "externalWritePerformed": False,
        }
        _write_json(args.output, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 9
    try:
        access_grant = access_store.reserve_access(
            entry_point=request.access_entry_point,
            operation_kind=request.expected_action_kind,
            owner_id=f"candidate_application_executor:{os.getpid()}",
            request_fingerprint=request.access_request_fingerprint,
            external_write_intent=external_write_intent,
            lease_seconds=(24 * 60 * 60 if wait_for_approval else 30 * 60),
        )
        access_store.mark_started(access_grant)
    except PlatformAccessBlocked as exc:
        payload = {
            "status": "blocked",
            "reason": str(exc),
            "accessId": exc.access_id,
            "externalWritePerformed": False,
        }
        _write_json(args.output, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 9
    try:
        try:
            with reserve_browser_profile(
                profile_directory,
                owner="candidate_application_executor",
            ):
                return_code = await _run_preview_with_reserved_profile(
                    args,
                    request,
                    profile_directory=profile_directory,
                    wait_for_approval=wait_for_approval,
                    use_automation_campaign=use_automation_campaign,
                )
        except BrowserProfileInUse as exc:
            payload: dict[str, object] = {
                "status": "blocked",
                "reason": str(exc),
                "nextStep": "等待当前登录、岗位采集或发送任务结束；系统不会自动重试",
            }
            _write_json(args.output, payload)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return_code = 7
        result_payload: dict[str, object] = {}
        if args.output.is_file():
            loaded = json.loads(args.output.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                result_payload = loaded
        serialized = json.dumps(result_payload, ensure_ascii=False).casefold()
        security_categories = {
            "forbidden_403": ("403", "/403.html", "forbidden"),
            "platform_code_32": ("code=32", "code 32"),
            "captcha": ("captcha", "验证码", "滑块验证"),
            "identity_verification": ("真人验证", "身份验证", "设备验证"),
            "access_restricted": ("访问限制", "异常访问行为", "访问受限"),
            "security_page_detected": ("平台安全类页面已检测",),
            "redirect_loop": ("redirect loop", "重定向循环", "too many redirects"),
            "dom_instability": ("页面在持续刷新", "页面在采集期间发生刷新"),
        }
        security_category = next(
            (
                category
                for category, markers in security_categories.items()
                if any(marker.casefold() in serialized for marker in markers)
            ),
            "",
        )
        if security_category:
            access_store.require_manual_action(
                reason_code=security_category,
                reason_detail="隔离执行器检测到平台安全类页面或响应，首次分类后立即停止",
                evidence_summary=(
                    f"入口={request.access_entry_point}；访问记录={access_grant.access_id}；"
                    "未安排自动重试、换号或并发访问"
                ),
            )
        submission = result_payload.get("submission")
        confirmed = bool(
            isinstance(submission, dict)
            and submission.get("status") == "succeeded"
            and submission.get("outcomeConfirmed") is True
        )
        if security_category:
            terminal_status = "blocked"
            result_category = security_category
        elif external_write_intent and not confirmed:
            terminal_status = "unknown_outcome"
            result_category = "external_write_not_platform_confirmed"
        elif return_code == 0:
            terminal_status = "completed"
            result_category = (
                "platform_confirmed_external_write"
                if confirmed
                else "preview_completed"
            )
        else:
            terminal_status = "failed"
            result_category = f"executor_exit_{return_code}"
        access_store.finish_access(
            access_grant,
            status=terminal_status,
            result_category=result_category,
            result_detail=str(result_payload.get("reason", ""))[:2000],
            external_write_confirmed=confirmed,
            platform_confirmation_ref=(
                str(submission.get("executionPreviewId", ""))
                if isinstance(submission, dict)
                else ""
            ),
        )
        return return_code
    except BaseException as exc:
        try:
            access_store.finish_access(
                access_grant,
                status=("unknown_outcome" if external_write_intent else "failed"),
                result_category="executor_process_exception",
                result_detail=str(exc),
            )
        except Exception:
            pass
        raise


def main() -> int:
    args = build_parser().parse_args()
    request = _load_request(args.request_file)
    if args.command == "validate-request":
        print(json.dumps(request.to_payload(), ensure_ascii=False, indent=2))
        return 0
    return asyncio.run(
        _run_preview(
            args,
            request,
            wait_for_approval=args.command == "run-review-session",
            use_automation_campaign=args.command == "run-auto",
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
