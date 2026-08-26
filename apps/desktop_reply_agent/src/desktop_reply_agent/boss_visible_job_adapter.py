"""Exact BOSS job verification through an ordinary visible Chrome window."""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import replace
from datetime import datetime, timezone
import re
import time
from typing import Callable, Protocol
from urllib.parse import urlparse

from .boss_desktop_execution import (
    APPLICATION_ACTION_LABELS,
    APPLICATION_SUCCESS_MARKERS,
    BossDesktopBindingMismatch,
    BossDesktopExecutionRunner,
    DesktopSnapshot,
    PywinautoBossDesktopBackend,
    _company_visible,
    _contains_text,
    _normalized_text,
)
from .boss_job_adapter import BossJobAdapter
from .browser_automation import BrowserRuntime
from .job_listing_status import ACTIVE_PUBLIC, evaluate_job_listing_status
from .job_source_adapter import BrowserJobListing


_JD_START_MARKERS = (
    "职位描述",
    "岗位职责",
    "岗位描述",
    "职位详情",
    "工作内容",
)


def _company_visible_on_exact_page(
    values: tuple[str, ...],
    company_name: str,
) -> bool:
    """Bind a short BOSS brand only when it appears as a semantic UI row.

    The shared matcher deliberately rejects aliases shorter than three
    characters, which is appropriate for arbitrary page text but excludes
    legitimate two-character brands such as ``百度``.  On an exact detail page
    we may accept a two-character name only when accessibility exposes it as a
    standalone row or as the labelled legal-name row.  This avoids matching a
    coincidental mention in the JD or recommended-job text.
    """

    combined = " ".join(values)
    if _company_visible(combined, company_name):
        return True
    normalized_company = _normalized_text(company_name)
    if len(normalized_company) != 2:
        return False
    legal_name_prefix = _normalized_text("公司名称") + normalized_company
    for value in values:
        normalized_value = _normalized_text(value)
        if normalized_value == normalized_company:
            return True
        if normalized_value.startswith(legal_name_prefix):
            return True
    return False


def _is_generic_boss_container_url(value: str) -> bool:
    """Allow a same-origin SPA container only when it exposes no other job id."""

    try:
        parsed = urlparse(value.strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").casefold().rstrip(".")
    trusted_host = host == "zhipin.com" or host.endswith(".zhipin.com")
    return bool(
        parsed.scheme in {"http", "https"}
        and trusted_host
        and "/job_detail/" not in parsed.path.casefold()
    )
_JD_END_MARKERS = (
    "职位福利",
    "工作地址",
    "职位发布者",
    "公司介绍",
    "公司基本信息",
    "相似职位",
    "看过该职位的人",
)
_ALREADY_CONTACTED_MARKERS = (
    "继续沟通",
    "已沟通",
    "沟通中",
    "已投递",
)
_PRIVATE_DIGITS = str.maketrans(
    {chr(0xE031 + index): str(index) for index in range(10)}
)
_RECRUITER_ACTIVITY_PATTERN = re.compile(
    r"^(?P<name>[A-Za-z\u3400-\u9fff·•]{1,24})\s+"
    r"(?P<activity>在线|(?:刚刚|今日|昨日|本周|本月|"
    r"\d+(?:分钟|小时|天|日|周|月|个月)内?)活跃)$"
)
_RECRUITER_ROLE_MARKERS = (
    "HR",
    "招聘",
    "架构师",
    "创始人",
    "负责人",
    "人力资源",
)


class _VisibleJobBackend(Protocol):
    def wait_for_snapshot(self, timeout_seconds: float = 30.0) -> DesktopSnapshot: ...

    def snapshot(self) -> DesktopSnapshot: ...

    def accessible_text(self, snapshot: DesktopSnapshot) -> tuple[str, ...]: ...

    def current_url(self, snapshot: DesktopSnapshot) -> str: ...


def _deduplicated_lines(values: tuple[str, ...]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = " ".join(value.split())
        fingerprint = _normalized_text(normalized)
        if not normalized or not fingerprint or fingerprint in seen:
            continue
        seen.add(fingerprint)
        result.append(normalized)
    return result


def extract_visible_jd(values: tuple[str, ...]) -> str:
    """Extract one bounded JD block from ordered accessibility text nodes."""

    lines = _deduplicated_lines(values)
    start = next(
        (
            index
            for index, line in enumerate(lines)
            if any(_contains_text(line, marker) for marker in _JD_START_MARKERS)
        ),
        -1,
    )
    if start < 0:
        return ""
    selected: list[str] = []
    for line in lines[start:]:
        if selected and any(_contains_text(line, marker) for marker in _JD_END_MARKERS):
            break
        selected.append(line)
        if sum(len(item) for item in selected) >= 50_000:
            break
    text = "\n".join(selected).strip()
    return text if len(text) >= 80 else ""


def extract_visible_recruiter(values: tuple[str, ...]) -> tuple[str, str]:
    """Extract only an explicit BOSS recruiter-name/activity pair.

    The exact job page currently exposes values such as ``王女士 2周内活跃``
    or two adjacent nodes ``李晓兵`` / ``刚刚活跃``.  Requiring the activity
    marker avoids guessing a person from arbitrary JD or company text.
    """

    lines = _deduplicated_lines(values)
    for index, line in enumerate(lines):
        matched = _RECRUITER_ACTIVITY_PATTERN.fullmatch(line)
        if matched is not None:
            return matched.group("name"), matched.group("activity")
        if not _RECRUITER_ACTIVITY_PATTERN.fullmatch(f"候选人 {line}"):
            continue
        if index <= 0:
            continue
        name = lines[index - 1]
        if re.fullmatch(r"[A-Za-z\u3400-\u9fff·•]{1,24}", name):
            return name, line
    for index, line in enumerate(lines[:-1]):
        if re.fullmatch(r"[A-Za-z\u3400-\u9fff·•]{1,20}(?:先生|女士)", line) is None:
            continue
        role = lines[index + 1]
        if any(_contains_text(role, marker) for marker in _RECRUITER_ROLE_MARKERS):
            return line, ""
    return "", ""


class BossVisibleJobAdapter:
    """Verify one exact job without Playwright, CDP, stealth, or page scripting."""

    adapter_id = BossJobAdapter.adapter_id
    display_name = BossJobAdapter.display_name

    def __init__(
        self,
        runtime: BrowserRuntime | None = None,
        *,
        backend_factory: Callable[[], _VisibleJobBackend] = PywinautoBossDesktopBackend,
        session_factory: Callable[[str], AbstractContextManager[object]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        timeout_seconds: float = 45.0,
    ) -> None:
        self.runtime = runtime or BrowserRuntime()
        self.backend_factory = backend_factory
        self.session_factory = session_factory or (
            lambda url: self.runtime.open_visible_session(self.adapter_id, url)
        )
        self.sleep = sleep
        self.timeout_seconds = max(1.0, timeout_seconds)

    def verify_job_detail(
        self,
        listing: BrowserJobListing,
        *,
        headless: bool = False,
    ) -> BrowserJobListing:
        if headless:
            raise BossDesktopBindingMismatch(
                "BOSS 精确岗位核验禁止无头模式；请使用普通可见项目 Chrome"
            )
        expected_external_id = listing.external_id.strip()
        target = BossJobAdapter.canonical_detail_url(
            listing.detail_url,
            expected_external_id=expected_external_id,
        )
        backend = self.backend_factory()
        final_snapshot: DesktopSnapshot | None = None
        final_url = ""
        final_values: tuple[str, ...] = ()
        final_jd = ""
        used_launch_target_fallback = False
        used_search_card_provenance = False
        with self.session_factory(target):
            snapshot = backend.wait_for_snapshot(timeout_seconds=self.timeout_seconds)
            # Browser startup and first UIA attachment do not consume the
            # budget for binding the exact job, complete JD and action state.
            deadline = time.monotonic() + self.timeout_seconds
            if hasattr(backend, "click"):
                popup_closers = [
                    element
                    for element in snapshot.elements
                    if element.enabled
                    and element.control_type.casefold() == "button"
                    and _normalized_text(element.name) == _normalized_text("关闭")
                    and snapshot.top + 100 <= element.top <= snapshot.top + 260
                    and element.left >= snapshot.left + int(snapshot.width * 0.7)
                ]
                if len(popup_closers) == 1:
                    backend.click(snapshot, popup_closers[0])
                    self.sleep(0.5)
                    snapshot = backend.snapshot()
                    BossDesktopExecutionRunner._raise_for_security(snapshot)
            while True:
                BossDesktopExecutionRunner._raise_for_security(snapshot)
                try:
                    values = backend.accessible_text(snapshot)
                    combined = " ".join((snapshot.window_title, *values))
                    current_url = backend.current_url(snapshot)
                except Exception as exc:
                    if time.monotonic() >= deadline:
                        detail = " ".join(str(exc).split())
                        raise BossDesktopBindingMismatch(
                            "普通可见 BOSS 精确岗位页的只读 UI 快照未能稳定就绪；"
                            + (detail or f"{type(exc).__name__}: {exc!r}")
                        ) from exc
                    self.sleep(0.25)
                    snapshot = backend.wait_for_snapshot(
                        timeout_seconds=min(
                            3.0,
                            max(1.0, deadline - time.monotonic()),
                        )
                    )
                    continue
                try:
                    observed_external_id = BossJobAdapter.detail_external_id(current_url)
                except ValueError:
                    observed_external_id = ""
                url_matches = observed_external_id == expected_external_id
                job_title_matches = _contains_text(combined, listing.job_title)
                company_matches = _company_visible_on_exact_page(
                    values,
                    listing.company_name,
                )
                identity_matches = bool(job_title_matches and company_matches)
                jd_text = extract_visible_jd(values)
                visible_status = evaluate_job_listing_status(
                    source=self.display_name,
                    url=current_url or target,
                    visible_status_text=combined,
                    page_html="",
                    raw_metadata=listing.raw_metadata,
                    explicit_status=listing.listing_status or ACTIVE_PUBLIC,
                )
                terminal_listing = visible_status.terminal
                has_action_state = any(
                    _contains_text(combined, marker)
                    for marker in (*APPLICATION_ACTION_LABELS, *_ALREADY_CONTACTED_MARKERS)
                )
                salary_matches = bool(
                    not listing.salary_text.strip()
                    or _contains_text(
                        combined.translate(_PRIVATE_DIGITS),
                        listing.salary_text,
                    )
                )
                title_identity_matches = bool(
                    _contains_text(snapshot.window_title, listing.job_title)
                    and _company_visible(snapshot.window_title, listing.company_name)
                )
                if (
                    identity_matches
                    and jd_text
                    and (has_action_state or terminal_listing)
                    and url_matches
                ):
                    final_snapshot = snapshot
                    final_url = current_url
                    final_values = values
                    final_jd = jd_text
                    break
                launch_target_fallback_allowed = bool(
                    not observed_external_id
                    and (
                        not current_url.strip()
                        or _is_generic_boss_container_url(current_url)
                    )
                )
                if (
                    launch_target_fallback_allowed
                    and identity_matches
                    and salary_matches
                    and (
                        title_identity_matches
                        or listing.raw_metadata.get("search_card_bound") is True
                    )
                    and jd_text
                    and (has_action_state or terminal_listing)
                ):
                    # Current Chrome builds may expose either no address-bar value
                    # or a same-origin SPA container URL while showing the exact
                    # detail overlay. The browser was launched with one canonical
                    # target, so accept it only when the exact title, company,
                    # decoded search-card salary, full JD and action state bind.
                    # Any observable different job id or off-origin URL remains a
                    # hard rejection.
                    final_snapshot = snapshot
                    final_url = target
                    final_values = values
                    final_jd = jd_text
                    used_launch_target_fallback = True
                    used_search_card_provenance = not title_identity_matches
                    break
                if (
                    identity_matches
                    and jd_text
                    and (has_action_state or terminal_listing)
                    and observed_external_id
                ):
                    raise BossDesktopBindingMismatch(
                        "普通可见 BOSS 页面跳转到了其他岗位；已停止且不会搜索替代岗位"
                    )
                if time.monotonic() >= deadline:
                    failure_evidence = self.runtime.save_text_evidence(
                        "boss_visible_exact_detail_failure",
                        current_url or target,
                        "\n".join(_deduplicated_lines(values)),
                    )
                    diagnostic = ";".join(
                        (
                            f"job_title={job_title_matches}",
                            f"company={company_matches}",
                            f"jd={bool(jd_text)}",
                            f"action={has_action_state}",
                            f"terminal={terminal_listing}",
                            f"url={url_matches}",
                            f"observed_id={observed_external_id}",
                            f"current_url={current_url[:500]}",
                            f"launch_fallback={launch_target_fallback_allowed}",
                            f"salary={salary_matches}",
                            f"title_window={title_identity_matches}",
                            "search_card="
                            + str(
                                listing.raw_metadata.get("search_card_bound")
                                is True
                            ),
                            f"evidence={failure_evidence.name}",
                        )
                    )
                    raise BossDesktopBindingMismatch(
                        "普通可见 BOSS 页面未能同时确认精确 URL、公司、岗位、完整 JD 和沟通状态；"
                        + diagnostic
                    )
                self.sleep(0.25)
                snapshot = backend.wait_for_snapshot(
                    timeout_seconds=min(
                        3.0,
                        max(1.0, deadline - time.monotonic()),
                    )
                )

        assert final_snapshot is not None
        resolved_external_id = BossJobAdapter.detail_external_id(final_url)
        if resolved_external_id != expected_external_id:
            raise BossDesktopBindingMismatch(
                "普通可见 BOSS 页面跳转到了其他岗位；已停止且不会搜索替代岗位"
            )
        combined = " ".join((final_snapshot.window_title, *final_values))
        status = evaluate_job_listing_status(
            source=self.display_name,
            url=final_url,
            visible_status_text=combined,
            page_html="",
            raw_metadata=listing.raw_metadata,
            explicit_status=listing.listing_status or ACTIVE_PUBLIC,
        )
        already_contacted = any(
            _contains_text(combined, marker) for marker in _ALREADY_CONTACTED_MARKERS
        )
        can_contact = any(
            _contains_text(combined, marker) for marker in APPLICATION_ACTION_LABELS
        )
        if not status.terminal and not already_contacted and not can_contact:
            raise BossDesktopBindingMismatch(
                "普通可见 BOSS 页面没有唯一的新沟通入口，已停止且不会点击"
            )
        if not status.terminal:
            status = evaluate_job_listing_status(
                source=self.display_name,
                url=final_url,
                visible_status_text=combined,
                page_html="",
                raw_metadata=listing.raw_metadata,
                explicit_status=ACTIVE_PUBLIC,
            )
        evidence = self.runtime.save_text_evidence(
            "boss_visible_exact_detail",
            final_url,
            "\n".join(_deduplicated_lines(final_values)),
        )
        metadata = dict(listing.raw_metadata)
        metadata.update(
            {
                "campaign_bound_exact_target_snapshot": True,
                "visible_desktop_exact_verification": True,
                "browser_control_surface": "windows_accessibility",
                "cdp_attached": False,
                "headless": False,
                "exact_url_readback": not used_launch_target_fallback,
                "launch_target_fallback": used_launch_target_fallback,
                "observed_container_url": (
                    current_url if used_launch_target_fallback else ""
                ),
                "binding_evidence": (
                    (
                        "canonical_launch_target+boss_container+search_card+company+salary+jd+action"
                        if used_search_card_provenance
                        else (
                            "canonical_launch_target+boss_container+window_title+company+salary+jd+action"
                            if current_url
                            else "canonical_launch_target+window_title+company+salary+jd+action"
                        )
                    )
                    if used_launch_target_fallback
                    else "address_bar_exact_id+company+job+jd+action"
                ),
                "already_contacted": already_contacted,
                "new_contact_available": can_contact and not already_contacted,
            }
        )
        observed_at = datetime.now(timezone.utc).isoformat()
        recruiter_name, recruiter_activity = extract_visible_recruiter(final_values)
        return replace(
            listing,
            source=self.display_name,
            detail_url=final_url,
            jd_text=final_jd,
            source_page_url=final_url,
            source_page_title=final_snapshot.window_title,
            evidence_path=str(evidence),
            raw_metadata=metadata,
            captured_at=observed_at,
            listing_status=status.status,
            listing_status_reason=status.reason,
            listing_status_observed_at=observed_at,
            listing_status_source=status.evidence_kind,
            recruiter_name=recruiter_name or listing.recruiter_name,
            recruiter_activity_text=(
                recruiter_activity or listing.recruiter_activity_text
            ),
            recruiter_activity_observed_at=(
                observed_at
                if recruiter_activity
                else listing.recruiter_activity_observed_at
            ),
            recruiter_activity_source=(
                "boss_visible_exact_job_page"
                if recruiter_activity
                else listing.recruiter_activity_source
            ),
        )
