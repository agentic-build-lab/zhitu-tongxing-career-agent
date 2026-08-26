from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import asyncio
import os

from candidate_platform_plugins import (
    EXECUTOR_MODEL_ENVIRONMENT_NAMES,
    ExecutionApprovalGrant,
    PlatformExecutionApprovalStore,
    select_executor_model,
)

from .models import ExecutionRequest, ExecutionResult
from .browser_contract import (
    bind_and_validate_system_chrome,
    ordinary_direct_browser_profile_kwargs,
    system_chrome_executable,
)
from .safety import (
    classify_external_action,
    element_snapshot,
    final_control_candidates,
    is_final_external_action,
    is_sensitive_input,
    page_snapshot,
)

EXECUTOR_ENVIRONMENT_NAMES = EXECUTOR_MODEL_ENVIRONMENT_NAMES


def _local_environment_value(name: str) -> str:
    if name not in EXECUTOR_ENVIRONMENT_NAMES:
        return ""
    candidates = [Path.cwd() / ".env"]
    candidates.extend(parent / ".env" for parent in Path(__file__).resolve().parents)
    for path in dict.fromkeys(candidates):
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            continue
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() != name:
                continue
            normalized = value.strip()
            if (
                len(normalized) >= 2
                and normalized[0] == normalized[-1]
                and normalized[0] in {"'", '"'}
            ):
                normalized = normalized[1:-1]
            return normalized.strip()
    return ""


def executor_environment_value(name: str, default: str = "") -> str:
    if name not in EXECUTOR_ENVIRONMENT_NAMES:
        return default
    return os.environ.get(name, "").strip() or _local_environment_value(name) or default


@dataclass(slots=True)
class PreparedExecution:
    request: ExecutionRequest
    result: ExecutionResult
    browser_session: Any
    tools: Any


def create_llm_from_environment() -> Any:
    values = {
        name: executor_environment_value(name)
        for name in EXECUTOR_ENVIRONMENT_NAMES
    }
    selection = select_executor_model(values)
    if not selection.ready:
        raise RuntimeError(selection.reason)
    provider = selection.provider
    model = selection.model
    if provider in {"openai", "deepseek", "zhipu"}:
        from browser_use import ChatOpenAI

        return ChatOpenAI(
            model=model,
            api_key=selection.api_key,
            base_url=selection.base_url or None,
            temperature=0,
        )
    if provider == "anthropic":
        from browser_use import ChatAnthropic

        return ChatAnthropic(
            model=model,
            api_key=selection.api_key,
            temperature=0,
        )
    if provider == "google":
        from browser_use import ChatGoogle

        return ChatGoogle(
            model=model,
            api_key=selection.api_key,
            temperature=0,
        )
    if provider == "ollama":
        from browser_use import ChatOllama

        return ChatOllama(
            model=model,
            host=executor_environment_value(
                "OLLAMA_HOST",
                "http://localhost:11434",
            ),
            temperature=0,
        )
    raise RuntimeError("不支持的执行器模型提供方")


def build_guarded_tools(blocked_attempts: list[dict[str, Any]]) -> Any:
    from browser_use import ActionResult, Tools
    from browser_use.tools.views import ClickElementActionIndexOnly, InputTextAction

    tools = Tools(
        exclude_actions=[
            "click",
            "input",
            "search",
            "send_keys",
            "evaluate",
            "write_file",
            "replace_file",
            "save_as_pdf",
        ]
    )
    # Tools keeps the index click implementation even when the public click
    # action is excluded. We expose it only through the guarded wrapper.
    guarded_click_by_index = tools._click_by_index
    original_tools = Tools()
    original_input = original_tools.registry.registry.actions["input"].function
    # The initial exclusions prevent the default implementations from being
    # registered. Remove only the registry deny markers so our guarded
    # replacements can use the canonical action names.
    tools.registry.exclude_actions.remove("click")
    tools.registry.exclude_actions.remove("input")

    @tools.action(
        "Click one non-final element by index. Submission, sending, account and verification actions are blocked.",
        param_model=ClickElementActionIndexOnly,
    )
    async def click(
        params: ClickElementActionIndexOnly,
        browser_session,
    ) -> ActionResult:
        node = await browser_session.get_element_by_index(params.index)
        if node is None:
            return ActionResult(error=f"Element index {params.index} is no longer available")
        snapshot = element_snapshot(node, index=params.index)
        if is_final_external_action(
            label=str(snapshot["label"]),
            attributes=dict(snapshot["attributes"]),
        ):
            blocked_attempts.append({**snapshot, "reason": "final_external_action"})
            return ActionResult(
                error="安全边界：最终提交、发送、沟通、注册或验证码动作已拦截，必须生成预览并由用户单独批准"
            )
        return await guarded_click_by_index(params, browser_session)

    @tools.action(
        "Input confirmed candidate text into a non-sensitive field. Password, OTP, identity and verification inputs are blocked.",
        param_model=InputTextAction,
    )
    async def input(
        params: InputTextAction,
        browser_session,
    ) -> ActionResult:
        node = await browser_session.get_element_by_index(params.index)
        if node is None:
            return ActionResult(error=f"Element index {params.index} is no longer available")
        snapshot = element_snapshot(node, index=params.index)
        if is_sensitive_input(
            label=str(snapshot["label"]),
            attributes=dict(snapshot["attributes"]),
        ):
            blocked_attempts.append({**snapshot, "reason": "sensitive_input"})
            return ActionResult(
                error="安全边界：密码、验证码、身份资料或其他敏感输入必须由用户本人处理"
            )
        return await original_input(
            params=params,
            browser_session=browser_session,
            has_sensitive_data=False,
            sensitive_data={},
        )

    # Agent initialization may attempt to enable coordinate clicking for some
    # vision models. Coordinates cannot be inspected against the DOM control
    # snapshot, so never allow that operation to replace the guarded click.
    tools.set_coordinate_clicking = lambda enabled: None
    return tools


class BrowserUsePreviewRunner:
    def __init__(
        self,
        *,
        profile_directory: Path,
        approval_store: PlatformExecutionApprovalStore,
        llm: Any | None = None,
        browser_executable: Path | None = None,
    ) -> None:
        self.profile_directory = profile_directory
        self.approval_store = approval_store
        self.llm = llm
        self.browser_executable = browser_executable

    @staticmethod
    async def _stop_browser_session(browser_session: Any) -> None:
        # Cleanup failure is intentionally not suppressed: an executor that
        # cannot prove its browser stopped must fail loudly and remain closed.
        await browser_session.stop()

    @staticmethod
    def _browser_use_runtime_types() -> tuple[Any, Any, Any]:
        from browser_use import Agent, BrowserProfile, BrowserSession

        return Agent, BrowserProfile, BrowserSession

    async def run_preview(self, request: ExecutionRequest) -> PreparedExecution:
        self.profile_directory.mkdir(parents=True, exist_ok=True)
        blocked_attempts: list[dict[str, Any]] = []
        tools = build_guarded_tools(blocked_attempts)
        allowed_domains = [
            value
            for domain in request.allowed_domains
            for value in (domain, f"*.{domain}")
        ]
        Agent, BrowserProfile, BrowserSession = self._browser_use_runtime_types()
        browser_profile = BrowserProfile(
            **ordinary_direct_browser_profile_kwargs(
                self.profile_directory,
                allowed_domains=allowed_domains,
            )
        )
        browser_session = BrowserSession(browser_profile=browser_profile)
        try:
            bind_and_validate_system_chrome(
                browser_session.browser_profile,
                profile_directory=self.profile_directory,
                chrome_executable=(
                    self.browser_executable or system_chrome_executable()
                ),
            )
            agent = Agent(
                task=request.task_prompt,
                llm=self.llm or create_llm_from_environment(),
                browser_session=browser_session,
                tools=tools,
                available_file_paths=(
                    [request.attachment_path] if request.attachment_path else []
                ),
                directly_open_url=True,
                max_actions_per_step=2,
                # A platform/security failure is terminal for this invocation.
                # The access ledger owns any later human-reviewed decision; the
                # browser agent must never retry the page automatically.
                max_failures=1,
                use_vision=True,
                calculate_cost=True,
                final_response_after_failure=True,
            )
            history = await agent.run(max_steps=request.max_steps)
            state = await browser_session.get_browser_state_summary(
                include_screenshot=False
            )
        except BaseException:
            await self._stop_browser_session(browser_session)
            raise
        selector_map = state.dom_state.selector_map
        controls = final_control_candidates(selector_map)
        snapshot = page_snapshot(
            current_url=state.url,
            page_title=state.title,
            selector_map=selector_map,
            final_controls=controls,
        )
        blockers: list[str] = []
        visible_state = state.dom_state.llm_representation().casefold()
        security_markers = (
            "403",
            "code=32",
            "captcha",
            "验证码",
            "真人验证",
            "身份验证",
            "设备验证",
            "访问限制",
            "异常访问行为",
            "安全验证",
            "完成验证后",
        )
        security_material = (
            f"{state.url} {state.title} {visible_state}"
        ).casefold()
        if any(marker.casefold() in security_material for marker in security_markers):
            blockers.append("平台安全类页面已检测，立即停止且禁止自动重试")
        current = urlparse(state.url)
        target = urlparse(request.target_url)
        same_chat_page = (
            request.expected_action_kind == "hr_message"
            and current.scheme == target.scheme
            and (current.hostname or "").casefold()
            == (target.hostname or "").casefold()
            and current.path.rstrip("/") == target.path.rstrip("/")
        )
        if state.url != request.target_url and not same_chat_page:
            blockers.append("当前页面网址与批准岗位网址不一致")
        if len(controls) != 1:
            blockers.append(f"最终外部动作控件数量为{len(controls)}，必须唯一")
        final_control = controls[0] if len(controls) == 1 else {}
        if final_control:
            action_kind = classify_external_action(
                label=str(final_control.get("label", "")),
                attributes=(
                    dict(final_control.get("attributes", {}))
                    if isinstance(final_control.get("attributes"), dict)
                    else {}
                ),
            )
            if action_kind != request.expected_action_kind:
                blockers.append(
                    "页面最终动作类型与请求绑定不一致："
                    f"期望{request.expected_action_kind}，实际{action_kind}"
                )
        control_hash = str(final_control.get("controlHash", "0" * 64))
        ready = not blockers and len(controls) == 1
        stored = self.approval_store.register_preview(
            request_preview_id=request.preview_id,
            binding_hash=request.binding_hash,
            page_snapshot_hash=str(snapshot["pageSnapshotHash"]),
            final_control_hash=control_hash,
            target_url=state.url,
            final_control=final_control,
            ready=ready,
            review_reason="；".join(blockers),
        )
        result = ExecutionResult(
            request_preview_id=request.preview_id,
            binding_hash=request.binding_hash,
            target_url=request.target_url,
            current_url=state.url,
            page_title=state.title,
            page_snapshot_hash=str(snapshot["pageSnapshotHash"]),
            final_control_hash=control_hash,
            final_control=final_control,
            final_control_count=len(controls),
            ready_for_review=ready,
            blockers=tuple(blockers),
            blocked_action_attempts=tuple(blocked_attempts),
            agent_summary=history.final_result() or "",
            execution_preview_id=str(stored["executionPreviewId"]),
            live_submit_enabled=False,
        )
        return PreparedExecution(
            request=request,
            result=result,
            browser_session=browser_session,
            tools=tools,
        )

    async def submit_once(
        self,
        prepared: PreparedExecution,
        grant: ExecutionApprovalGrant,
    ) -> dict[str, Any]:
        from browser_use.tools.views import ClickElementActionIndexOnly

        state = await prepared.browser_session.get_browser_state_summary(
            include_screenshot=False
        )
        selector_map = state.dom_state.selector_map
        controls = final_control_candidates(selector_map)
        snapshot = page_snapshot(
            current_url=state.url,
            page_title=state.title,
            selector_map=selector_map,
            final_controls=controls,
        )
        if len(controls) != 1:
            raise PermissionError("最终控件不再唯一，必须重新预览")
        control = controls[0]
        self.approval_store.consume(
            grant,
            observed_binding_hash=prepared.request.binding_hash,
            observed_page_snapshot_hash=str(snapshot["pageSnapshotHash"]),
            observed_final_control_hash=str(control["controlHash"]),
        )
        # The token is consumed before the external write. Any interruption
        # after this point is fail-closed and becomes manual review on restart.
        click_result = await prepared.tools._click_by_index(
            ClickElementActionIndexOnly(index=int(control["index"])),
            prepared.browser_session,
        )
        await asyncio.sleep(3)
        state_after = await prepared.browser_session.get_browser_state_summary(
            include_screenshot=False
        )
        visible_state = state_after.dom_state.llm_representation().casefold()
        snapshot_after = page_snapshot(
            current_url=state_after.url,
            page_title=state_after.title,
            selector_map=state_after.dom_state.selector_map,
            final_controls=final_control_candidates(
                state_after.dom_state.selector_map
            ),
        )
        success_terms = (
            "投递成功",
            "已投递",
            "申请已提交",
            "消息已发送",
            "application submitted",
            "application sent",
        )
        expected_text = " ".join(
            prepared.request.expected_outcome_text.casefold().split()
        )
        if prepared.request.expected_action_kind == "hr_message":
            confirmed = bool(
                expected_text
                and expected_text in " ".join(visible_state.split())
                and snapshot_after["fieldFingerprint"]
                != snapshot["fieldFingerprint"]
            )
        else:
            confirmed = any(
                term.casefold() in visible_state for term in success_terms
            )
        recorded = self.approval_store.record_outcome(
            grant.execution_preview_id,
            outcome=(
                "页面出现明确成功标识"
                if confirmed
                else "点击已执行，但页面没有出现可确认的成功标识"
            ),
            confirmed=confirmed,
        )
        return {
            "executionPreviewId": grant.execution_preview_id,
            "status": recorded["status"],
            "outcomeConfirmed": confirmed,
            "currentUrl": state_after.url,
            "pageTitle": state_after.title,
            "clickResult": str(click_result),
            "nextStep": (
                "投递已由页面明确确认"
                if confirmed
                else "结果不明确，必须人工检查且不得自动重试"
            ),
        }
