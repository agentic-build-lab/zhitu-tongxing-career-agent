from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import argparse
import json
import sys

from candidate_platform_plugins import (
    GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    PlatformExecutionApprovalStore,
)

from .browser_automation import BrowserRuntime
from .candidate_automation_store import CandidateAutomationStore
from .config import app_data_directory
from .zhilian_auto_apply import (
    ZHILIAN_HOME_URL,
    ZHILIAN_ALLOWED_PROFILE_IDS,
    ZHILIAN_PART_TIME_PLATFORM_ID,
    ZHILIAN_PLATFORM_ID,
    ZhilianApplyLedger,
    ZhilianAutoApplyConfig,
    ZhilianAutoApplyRunner,
    ZhilianControlStore,
    ZhilianSafetyStop,
    validate_zhilian_url,
)


DEFAULT_CONFIG_PATH = Path("config/zhilian_auto_apply.json")
ZHILIAN_ARM_CONFIRMATION = "I_AUTHORIZE_ZHILIAN_APPLICATION_ONLY"
ZHILIAN_FULL_TIME_PROFILE_ID = ZHILIAN_PLATFORM_ID
ZHILIAN_PART_TIME_PROFILE_ID = ZHILIAN_PART_TIME_PLATFORM_ID


def _print(payload: object) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        rendered.encode(encoding)
    except (LookupError, UnicodeEncodeError):
        rendered = json.dumps(payload, ensure_ascii=True, indent=2)
    print(rendered)


def _paths(
    *,
    profile_id: str = ZHILIAN_FULL_TIME_PROFILE_ID,
    recover_incomplete_submissions: bool = True,
) -> tuple[
    CandidateAutomationStore,
    ZhilianControlStore,
    PlatformExecutionApprovalStore,
    ZhilianApplyLedger,
]:
    root = app_data_directory()
    ledger_path, approvals_path = _storage_paths(root, profile_id)
    return (
        CandidateAutomationStore(root / "candidate_automation.sqlite3"),
        ZhilianControlStore(ledger_path, profile_id=profile_id),
        PlatformExecutionApprovalStore(
            approvals_path,
            recover_incomplete_submissions=recover_incomplete_submissions,
        ),
        ZhilianApplyLedger(ledger_path),
    )


def _storage_paths(root: Path, profile_id: str) -> tuple[Path, Path]:
    normalized = str(profile_id).strip()
    if normalized not in ZHILIAN_ALLOWED_PROFILE_IDS:
        raise ValueError("智联账号浏览器档案不在项目白名单中")
    suffix = "" if normalized == ZHILIAN_FULL_TIME_PROFILE_ID else "_part_time"
    return (
        root / f"zhilian_auto_apply{suffix}.sqlite3",
        root / f"zhilian_execution_approvals{suffix}.sqlite3",
    )


def _config(path: Path) -> ZhilianAutoApplyConfig:
    return ZhilianAutoApplyConfig.from_json(path.resolve(strict=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="智联招聘独立、串行、可审计的仅投递运行器"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add_profile_argument(
        command: argparse.ArgumentParser,
        *,
        default: str = ZHILIAN_FULL_TIME_PROFILE_ID,
    ) -> None:
        command.add_argument(
            "--profile-id",
            choices=sorted(ZHILIAN_ALLOWED_PROFILE_IDS),
            default=default,
        )

    status = commands.add_parser("status", help="查看本地配置范围、运行和岗位账本")
    status.add_argument("--limit", type=int, default=100)
    add_profile_argument(status)
    configure = commands.add_parser(
        "configure",
        help="校验配置并把自动化范围固定为智联仅投递；不会开启总开关",
    )
    configure.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    add_profile_argument(configure)
    doctor = commands.add_parser("doctor", help="只读检查配置、简历和安全开关")
    doctor.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    add_profile_argument(doctor)
    audit_session = commands.add_parser(
        "audit-session",
        help="只核验登录和默认附件简历；不发现岗位、不投递、不发送消息",
    )
    audit_session.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    add_profile_argument(audit_session)
    arm = commands.add_parser(
        "arm",
        help="账号所有者明确确认后开启智联仅投递总开关；本命令不打开网页",
    )
    arm.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    arm.add_argument("--confirm", required=True)
    _add_bounded_batch_arguments(arm)
    add_profile_argument(arm)
    disarm = commands.add_parser(
        "disarm",
        help="只关闭智联独立外写开关；不影响BOSS，也不打开网页",
    )
    add_profile_argument(disarm)
    login = commands.add_parser(
        "login",
        help="打开智联项目专属浏览器，由账号所有者人工登录后关闭窗口",
    )
    login.add_argument("--url", default=ZHILIAN_HOME_URL)
    add_profile_argument(login)
    part_time_login = commands.add_parser(
        "login-part-time",
        help=(
            "Open the isolated Zhaopin part-time-account browser profile for "
            "manual owner login only; this never enables applications"
        ),
    )
    part_time_login.add_argument("--url", default=ZHILIAN_HOME_URL)
    add_profile_argument(
        part_time_login,
        default=ZHILIAN_PART_TIME_PROFILE_ID,
    )
    dry_run = commands.add_parser(
        "dry-run",
        help="登录后只发现和筛选岗位，不点击投递",
    )
    dry_run.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    _add_bounded_batch_arguments(dry_run)
    add_profile_argument(dry_run)
    run = commands.add_parser(
        "run",
        help="总开关生效后自动发现并串行投递；不发送消息",
    )
    run.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    _add_bounded_batch_arguments(run)
    add_profile_argument(run)
    return parser


def _add_bounded_batch_arguments(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--keyword",
        action="append",
        default=[],
        help="Restrict this invocation to one or more explicit search terms",
    )
    command.add_argument("--maximum-results", type=int)
    command.add_argument("--maximum-scroll-rounds", type=int)
    command.add_argument("--maximum-applications", type=int)


def _bounded_batch_config(
    config: ZhilianAutoApplyConfig,
    args: argparse.Namespace,
) -> ZhilianAutoApplyConfig:
    updates: dict[str, object] = {}
    keywords = tuple(
        dict.fromkeys(
            " ".join(str(value).split())
            for value in getattr(args, "keyword", [])
            if " ".join(str(value).split())
        )
    )
    if keywords:
        updates["keywords"] = keywords
    for argument_name, field_name in (
        ("maximum_results", "maximum_results_per_keyword"),
        ("maximum_scroll_rounds", "maximum_scroll_rounds"),
        ("maximum_applications", "maximum_applications"),
    ):
        value = getattr(args, argument_name, None)
        if value is not None:
            updates[field_name] = value
    bounded = replace(config, **updates) if updates else config
    bounded.validate()
    return bounded


def _boss_settings_payload(store: CandidateAutomationStore) -> dict[str, object]:
    settings = store.load_settings()
    runtime = store.runtime_status()
    return {
        "automationPlatformScopes": settings.get("automationPlatformScopes", []),
        "automationActionScopes": settings.get("automationActionScopes", []),
        "masterExternalAutomationEnabled": settings.get(
            "masterExternalAutomationEnabled"
        ) is True,
        "executionEnabled": settings.get("executionEnabled") is True,
        "hrReplyExecutionEnabled": settings.get("hrReplyExecutionEnabled") is True,
        "bossActiveBrowserAutomationEnabled": settings.get(
            "bossActiveBrowserAutomationEnabled"
        ) is True,
        "runtime": runtime,
    }


def _control_blockers(
    control_store: ZhilianControlStore,
    approvals: PlatformExecutionApprovalStore,
    ledger: ZhilianApplyLedger,
    *,
    expected_config_hash: str = "",
) -> list[dict[str, str]]:
    control = control_store.status()
    interlock = approvals.external_write_status()
    blockers: list[dict[str, str]] = []
    master_enabled = control.get("armed") is True
    interlock_enabled = interlock.get("globalExternalWritesEnabled") is True
    if not master_enabled:
        if interlock_enabled:
            blockers.append(
                {
                    "reasonCode": "interlock_without_master_switch",
                    "reason": "智联开关关闭但智联独立外写锁仍处于开启状态",
                }
            )
        return blockers

    if expected_config_hash and control.get("configHash") != expected_config_hash:
        blockers.append(
            {
                "reasonCode": "config_binding_changed",
                "reason": "智联已授权配置与当前配置不一致",
            }
        )
    if not str(control.get("authorizationId", "")):
        blockers.append(
            {
                "reasonCode": "authorization_missing",
                "reason": "智联独立授权标识缺失",
            }
        )
    if not interlock_enabled:
        blockers.append(
            {
                "reasonCode": "external_interlock_off",
                "reason": "真实外写总锁没有随总开关生效",
            }
        )
    campaigns = approvals.list_automation_campaigns(include_inactive=False)
    campaign_ready = any(
        item.get("pluginName") == "zhilian_candidate"
        and int(item.get("maxApplications", 0)) > 0
        and int(item.get("maxHrMessages", 0)) == 0
        for item in campaigns
    )
    if not campaign_ready:
        blockers.append(
            {
                "reasonCode": "zhilian_campaign_missing",
                "reason": "缺少智联仅投递的有效活动额度",
            }
        )
    return blockers


def _configure(
    control_store: ZhilianControlStore,
    config: ZhilianAutoApplyConfig,
) -> dict[str, object]:
    saved = control_store.configure(
        config.fingerprint(),
        actor="user",
        note=(
            "智联候选人端仅投递；"
            f"minimumIntervalSeconds={config.minimum_interval_seconds};"
            f"maximumApplications={config.maximum_applications};"
            f"resumeSha256={config.resume_sha256}"
        ),
    )
    return {
        "status": "configured_read_only",
        "control": saved,
        "networkAccessPerformed": False,
        "externalWritePerformed": False,
        "nextStep": "保持智联独立开关关闭进行dry-run；真实投递时再明确arm",
    }


def _disarm_zhilian(
    control_store: ZhilianControlStore,
    approvals: PlatformExecutionApprovalStore,
    *,
    actor: str,
    note: str,
) -> dict[str, object]:
    approvals.set_global_external_writes_enabled(False)
    approvals.pause_all_automation_campaigns()
    return control_store.disarm(actor=actor, note=note)


def _arm_zhilian(
    control_store: ZhilianControlStore,
    approvals: PlatformExecutionApprovalStore,
    ledger: ZhilianApplyLedger,
    config: ZhilianAutoApplyConfig,
    *,
    actor: str,
    note: str,
) -> dict[str, object]:
    current = control_store.status()
    if current.get("armed") is True:
        if current.get("configHash") != config.fingerprint():
            raise ValueError("智联正在按另一份配置运行，请先关闭后再更改")
        blockers = _control_blockers(
            control_store,
            approvals,
            ledger,
            expected_config_hash=config.fingerprint(),
        )
        if blockers:
            raise ValueError("智联现有授权状态不完整，请先disarm后重新开启")
        campaign = next(
            item
            for item in approvals.list_automation_campaigns(include_inactive=False)
            if item.get("pluginName") == "zhilian_candidate"
        )
        return {"control": current, "campaign": campaign, "alreadyArmed": True}
    _configure(control_store, config)
    approvals.set_global_external_writes_enabled(
        True,
        confirmation=GLOBAL_EXTERNAL_WRITE_ENABLE_CONFIRMATION,
    )
    try:
        approvals.pause_all_automation_campaigns()
        campaign = approvals.create_automation_campaign(
            plugin_name="zhilian_candidate",
            allowed_domain="zhaopin.com",
            job_title_terms=["*"],
            expires_at=(datetime.now(timezone.utc) + timedelta(hours=48)).isoformat(),
            max_applications=config.maximum_applications,
            max_hr_messages=0,
        )
        control = control_store.arm(
            config.fingerprint(),
            actor=actor,
            note=note,
        )
    except Exception:
        approvals.set_global_external_writes_enabled(False)
        approvals.pause_all_automation_campaigns()
        control_store.disarm(
            actor="system",
            note="智联独立授权建立失败，已安全关闭",
        )
        raise
    return {"control": control, "campaign": campaign}


def main() -> int:
    args = build_parser().parse_args()
    profile_id = str(args.profile_id)
    if args.command == "login-part-time" and profile_id != ZHILIAN_PART_TIME_PROFILE_ID:
        _print(
            {
                "status": "blocked",
                "reasonCode": "account_binding_mismatch",
                "reason": "兼职登录命令只允许兼职智联浏览器档案",
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
        )
        return 2
    boss_store, control_store, approvals, ledger = _paths(
        profile_id=profile_id,
        # A runner startup is the recovery boundary. Read-only status/doctor
        # processes may be opened while a click is in flight and must never
        # relabel that live consumed approval as a crashed submission.
        recover_incomplete_submissions=args.command in {"run", "arm"},
    )
    if args.command == "status":
        blockers = _control_blockers(control_store, approvals, ledger)
        _print(
            {
                "status": "ready" if not blockers else "blocked",
                "zhilianControl": control_store.status(),
                "zhilianExternalWriteInterlock": approvals.external_write_status(),
                "bossControlReadOnly": _boss_settings_payload(boss_store),
                "parallelWithBossSupported": True,
                "blockers": blockers,
                "ledger": ledger.status(limit=args.limit),
            }
        )
        return 0 if not blockers else 3
    if args.command in {"login", "login-part-time"}:
        BrowserRuntime().run_login_session(
            profile_id,
            validate_zhilian_url(args.url),
        )
        _print(
            {
                "status": "login_window_closed",
                "profileScope": profile_id,
                "automationEnabled": False,
                "externalWritePerformed": False,
                "nextStep": "运行doctor或dry-run核验登录与默认简历",
            }
        )
        return 0
    if args.command == "disarm":
        control = _disarm_zhilian(
            control_store,
            approvals,
            actor="user",
            note="账号所有者通过智联独立运行器关闭智联外写开关",
        )
        blockers = _control_blockers(control_store, approvals, ledger)
        _print(
            {
                "status": "disarmed",
                "zhilianControl": control,
                "zhilianExternalWriteInterlock": approvals.external_write_status(),
                "bossControlChanged": False,
                "blockers": blockers,
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
        )
        return 0

    config = _config(args.config)
    if args.command in {"arm", "dry-run", "run"}:
        config = _bounded_batch_config(config, args)
    if config.profile_id != profile_id:
        _print(
            {
                "status": "blocked",
                "reasonCode": "account_binding_mismatch",
                "reason": (
                    "配置绑定的智联浏览器档案与命令指定档案不一致："
                    f"config={config.profile_id}; command={profile_id}"
                ),
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
        )
        return 2
    if args.command == "configure":
        try:
            payload = _configure(control_store, config)
        except ValueError as exc:
            _print(
                {
                    "status": "blocked",
                    "reasonCode": "configuration_change_refused",
                    "reason": str(exc),
                    "networkAccessPerformed": False,
                    "externalWritePerformed": False,
                }
            )
            return 2
        _print(payload)
        return 0
    if args.command == "arm":
        if args.confirm.strip() != ZHILIAN_ARM_CONFIRMATION:
            _print(
                {
                    "status": "blocked",
                    "reasonCode": "explicit_confirmation_required",
                    "reason": f"固定确认词必须为：{ZHILIAN_ARM_CONFIRMATION}",
                    "networkAccessPerformed": False,
                    "externalWritePerformed": False,
                }
            )
            return 2
        try:
            result = _arm_zhilian(
                control_store,
                approvals,
                ledger,
                config,
                actor="user",
                note=(
                    "账号所有者输入固定确认词，授权智联候选人端仅使用默认简历"
                    "串行提交application；不授权消息、BOSS或资料修改"
                ),
            )
        except ValueError as exc:
            _print(
                {
                    "status": "blocked",
                    "reasonCode": "configuration_change_refused",
                    "reason": str(exc),
                    "networkAccessPerformed": False,
                    "externalWritePerformed": False,
                }
            )
            return 2
        blockers = _control_blockers(
            control_store,
            approvals,
            ledger,
            expected_config_hash=config.fingerprint(),
        )
        if blockers:
            _disarm_zhilian(
                control_store,
                approvals,
                actor="system",
                note="智联仅投递开关生效后的本地一致性复核未通过，自动关闭",
            )
            _print(
                {
                    "status": "blocked",
                    "reasonCode": "post_arm_consistency_failed",
                    "blockers": blockers,
                    "networkAccessPerformed": False,
                    "externalWritePerformed": False,
                }
            )
            return 3
        _print(
            {
                "status": "armed_zhilian_application_only",
                **result,
                "zhilianExternalWriteInterlock": approvals.external_write_status(),
                "bossControlChanged": False,
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
                "nextStep": "仅在已完成dry-run后启动run或专用计划任务",
            }
        )
        return 0
    if args.command == "doctor":
        blockers = _control_blockers(
            control_store,
            approvals,
            ledger,
            expected_config_hash=(
                config.fingerprint()
                if control_store.status().get("armed") is True
                else ""
            ),
        )
        _print(
            {
                "status": "ready" if not blockers else "blocked",
                "config": config.public_payload(),
                "zhilianControl": control_store.status(),
                "zhilianExternalWriteInterlock": approvals.external_write_status(),
                "bossControlReadOnly": _boss_settings_payload(boss_store),
                "parallelWithBossSupported": True,
                "directBrowserArguments": BrowserRuntime.browser_arguments(
                    config.profile_id
                ),
                "blockers": blockers,
                "unknownOutcomeBlockers": ledger.unresolved_unknowns(),
                "networkAccessPerformed": False,
                "externalWritePerformed": False,
            }
        )
        return 0 if not blockers else 3

    runner = ZhilianAutoApplyRunner(
        config=config,
        browser_runtime=BrowserRuntime(),
        ledger=ledger,
        control_store=control_store,
        approval_store=approvals,
    )
    try:
        payload = (
            runner.audit_session()
            if args.command == "audit-session"
            else runner.run(dry_run=args.command == "dry-run")
        )
    except ZhilianSafetyStop as exc:
        payload = {
            "status": "manual_action_required" if exc.unknown_outcome else "blocked",
            "reasonCode": exc.reason_code,
            "reason": str(exc),
            "unknownOutcome": exc.unknown_outcome,
            "ledger": ledger.status(limit=200),
        }
        _print(payload)
        return 4 if exc.unknown_outcome else 2
    _print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
