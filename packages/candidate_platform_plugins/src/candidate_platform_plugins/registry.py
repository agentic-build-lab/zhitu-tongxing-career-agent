"""Validated YAML registry for candidate-side recruitment platform plugins.

The data model and rendering flow are adapted from LangHire's MIT-licensed
``backend/sources/registry.py`` at commit
e43d8faeaabe330a42697f02404580488d12088a. Unlike the upstream registry,
community plugins here are declarative, size-bounded, restricted to HTTPS
domains, and rendered with an immutable preview-only safety contract.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from pathlib import Path
from string import Formatter
from typing import Any, Iterable
from urllib.parse import urlencode, urlparse
import json
import os
import re
import shutil
import tempfile

import yaml


MAX_PLUGIN_BYTES = 256 * 1024
MAX_PROMPT_CHARS = 40_000
PLUGIN_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?$")
SUPPORTED_COUNTRIES = frozenset({"CN"})
SUPPORTED_CAPABILITIES = frozenset(
    {
        "collect_jobs",
        "fill_application",
        "upload_resume",
        "contact_hr",
    }
)
REQUIRED_FIELDS = frozenset(
    {
        "name",
        "display_name",
        "version",
        "author",
        "countries",
        "website",
        "allowed_domains",
        "capabilities",
        "collection_prompt",
        "apply_prompt",
    }
)
COLLECTION_FIELDS = frozenset(
    {
        "search_url",
        "title",
        "titles",
        "location",
        "locations",
        "max_jobs",
    }
)
APPLY_FIELDS = frozenset(
    {
        "job_url",
        "job_title",
        "company",
        "profile",
        "resume_path",
        "qa_bank",
        "cover_letter",
        "memories",
    }
)
PREVIEW_ONLY_CONTRACT = """\
不可变安全约束：
- 本次只能读取页面、填写尚未提交的表单、选择已明确提供的附件，并生成预览。
- 到达“提交申请”“发送简历”“发送消息”“确认”“报名”等最终外部写入动作前必须停止。
- 不得点击最终动作，不得发送消息，不得提交申请，不得领取邮箱验证码，不得创建账号或重置密码。
- 遇到登录、验证码、身份核验、隐私授权、薪资确认或页面含义不唯一时，停止并交给用户。
- 不得虚构候选人资料或替候选人回答尚未确认的问题；未知字段列入待确认清单。
- 最终输出当前网址、已填写字段、附件、未填写字段、最终动作控件文字和阻塞原因。
"""

DOMESTIC_PASSIVE_ACCESS_CONTRACT = """\
DOMESTIC_PASSIVE_ONLY:
- NO_AUTOMATIC_NAVIGATION: do not open, reload, redirect, scroll, paginate, or change filters automatically.
- USER_OPENED_SINGLE_TAB_ONLY: read one page that the user opened manually; do not create concurrent platform tabs.
- ONE_SNAPSHOT_PER_USER_ACTION: reuse the cached snapshot and deduplicate repeated requests.
- DIRECT_ROUTE_REQUIRED: use the platform-specific direct route only; no VPN, proxy, remote browser, or dynamic IP.
- NO_STEALTH_OR_BYPASS: do not spoof fingerprints, hide automation, solve CAPTCHAs, or bypass platform controls.
- FIRST_RISK_SIGNAL_CIRCUIT_BREAK: timeout, blank security page, CAPTCHA, verification, frequent/abnormal access, or HTTP 403 code 32 pauses the platform immediately.
- NO_RETRY_AFTER_RISK: no automatic refresh, repeated navigation, alternate-entry retry, browser switch, or page-inspection retry.
"""

CAMPAIGN_EXACT_TARGET_ACCESS_CONTRACT = """\
CAMPAIGN_EXACT_TARGET_ONLY:
- OPEN_BOUND_URL_ONCE: open only the exact job URL already bound to this automation campaign.
- NO_SEARCH_OR_DISCOVERY: do not open search pages, recommendations, other jobs, or concurrent platform tabs.
- EXACT_IDENTITY_REQUIRED: stop unless the final URL and visible job title match the bound job.
- DIRECT_ROUTE_REQUIRED: use the project Chrome profile and ordinary direct route only; no VPN, proxy, remote browser, or dynamic IP.
- NO_STEALTH_OR_BYPASS: do not spoof fingerprints, hide automation, solve CAPTCHAs, or bypass platform controls.
- FIRST_RISK_SIGNAL_CIRCUIT_BREAK: timeout, redirect, blank security page, CAPTCHA, verification, frequent/abnormal access, or HTTP 403 code 32 stops the platform immediately.
- NO_RETRY_AFTER_RISK: no automatic refresh, repeated navigation, alternate-entry retry, browser switch, account switch, or page-inspection retry.
"""

CAMPAIGN_SINGLE_WRITE_CONTRACT = """\
AUTOMATION_CAMPAIGN_SINGLE_WRITE:
- The enabled master switch and the bound automation campaign authorize exactly one final external write for this request.
- Open only the bound target once, revalidate the exact company, job, page state, draft, attachment and final control, then consume the campaign grant before the click/send.
- Stop before any write if login, CAPTCHA, human verification, risk control, identity ambiguity, stale content, duplicate contact, quota failure or an unexpected field appears.
- Never retry an attempted or ambiguous external write, switch account, open an alternative job, or run concurrent platform writes.
- Do not fabricate candidate facts or answer unknown screening questions.
- Report whether the action was not started, platform-confirmed, or unknown; only a visible platform confirmation counts as success.
"""

CAMPAIGN_APPLICATION_TEMPLATE = """\
精确绑定岗位：{job_url}
岗位：{job_title}
公司：{company}

候选人已确认资料：
{profile}

已确认问答：
{qa_bank}

简历附件：{resume_path}
首次沟通或求职信草稿：
{cover_letter}

同平台历史经验：
{memories}

仅当页面与上述绑定完全一致且自动授权消费成功时，
允许执行一次与请求 action kind 一致的最终动作。
"""


class PlatformPluginValidationError(ValueError):
    """Raised when a plugin cannot be admitted into the trusted registry."""


@dataclass(frozen=True, slots=True)
class PluginFilter:
    key: str
    label: str
    type: str = "select"
    options: tuple[dict[str, str], ...] = ()
    url_param: str = ""
    default: str = ""


@dataclass(frozen=True, slots=True)
class PlatformPlugin:
    name: str
    display_name: str
    version: str
    author: str
    description: str
    countries: tuple[str, ...]
    website: str
    allowed_domains: tuple[str, ...]
    capabilities: tuple[str, ...]
    requires_login: bool
    login_url: str
    search_url: str
    collection_prompt: str
    apply_prompt: str
    filters: tuple[PluginFilter, ...] = ()
    is_builtin: bool = False
    enabled: bool = True
    file_path: str = ""

    def supports_url(self, value: str) -> bool:
        host = _https_host(value)
        return bool(
            host
            and any(host == domain or host.endswith(f".{domain}") for domain in self.allowed_domains)
        )

    def render_collection_prompt(
        self,
        *,
        titles: Iterable[str],
        locations: Iterable[str],
        max_jobs: int,
        filters: dict[str, str] | None = None,
        user_opened_snapshot: bool = False,
    ) -> str:
        if self.name == "boss_jobs_candidate" and user_opened_snapshot is not True:
            raise PlatformPluginValidationError(
                "BOSS 只允许读取用户手动打开的单页快照；禁止自动导航"
            )
        title_values = [value.strip() for value in titles if value.strip()]
        location_values = [value.strip() for value in locations if value.strip()]
        bounded_max_jobs = max(1, min(int(max_jobs), 100))
        values = {
            "title": title_values[0] if title_values else "",
            "titles": "、".join(title_values),
            "location": location_values[0] if location_values else "",
            "locations": "、".join(location_values),
            "max_jobs": bounded_max_jobs,
        }
        search_url = self.search_url.format(**values) if self.search_url else self.website
        filter_pairs: list[tuple[str, str]] = []
        selected = filters or {}
        for plugin_filter in self.filters:
            value = selected.get(plugin_filter.key, plugin_filter.default).strip()
            if value and plugin_filter.url_param:
                filter_pairs.append((plugin_filter.url_param, value))
        if filter_pairs:
            search_url += ("&" if "?" in search_url else "?") + urlencode(filter_pairs)
        rendered = self.collection_prompt.format(search_url=search_url, **values)
        return (
            f"{PREVIEW_ONLY_CONTRACT}\n\n"
            f"{DOMESTIC_PASSIVE_ACCESS_CONTRACT}\n\n{rendered}"
        ).strip()

    def render_application_preview(
        self,
        *,
        job: dict[str, Any],
        profile: dict[str, Any],
        qa_bank: dict[str, str] | None = None,
        resume_path: str = "",
        cover_letter: str = "",
        memories: str = "",
        user_opened_snapshot: bool = False,
        campaign_bound_exact_target_snapshot: bool = False,
    ) -> str:
        if (
            self.name == "boss_jobs_candidate"
            and user_opened_snapshot is not True
            and campaign_bound_exact_target_snapshot is not True
        ):
            raise PlatformPluginValidationError(
                "BOSS 只允许处理用户手动打开的单页快照；禁止自动打开岗位"
            )
        job_url = str(job.get("url", "")).strip()
        if not self.supports_url(job_url):
            raise PlatformPluginValidationError("岗位网址不属于该插件允许的平台域名")
        values = {
            "job_url": job_url,
            "job_title": str(job.get("title", "")).strip(),
            "company": str(job.get("company", "")).strip(),
            "profile": _format_profile(profile),
            "resume_path": resume_path.strip(),
            "qa_bank": _format_qa_bank(qa_bank or {}),
            "cover_letter": cover_letter.strip(),
            "memories": memories.strip(),
        }
        rendered = (
            CAMPAIGN_APPLICATION_TEMPLATE.format(**values)
            if campaign_bound_exact_target_snapshot is True
            else self.apply_prompt.format(**values)
        )
        access_contract = (
            CAMPAIGN_EXACT_TARGET_ACCESS_CONTRACT
            if campaign_bound_exact_target_snapshot is True
            else DOMESTIC_PASSIVE_ACCESS_CONTRACT
        )
        safety_contract = (
            CAMPAIGN_SINGLE_WRITE_CONTRACT
            if campaign_bound_exact_target_snapshot is True
            else PREVIEW_ONLY_CONTRACT
        )
        return f"{safety_contract}\n\n{access_contract}\n\n{rendered}".strip()

    def public_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload.pop("collection_prompt", None)
        payload.pop("apply_prompt", None)
        payload["filters"] = [asdict(item) for item in self.filters]
        return payload


def _https_host(value: str, *, required: bool = False) -> str:
    parsed = urlparse(value.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not host or parsed.username or parsed.password:
        if required:
            raise PlatformPluginValidationError("插件网址必须是无内嵌凭据的完整 HTTPS 地址")
        return ""
    return host[4:] if host.startswith("www.") else host


def _validate_prompt(template: object, allowed_fields: frozenset[str], label: str) -> str:
    if not isinstance(template, str) or not template.strip():
        raise PlatformPluginValidationError(f"{label}不能为空")
    if len(template) > MAX_PROMPT_CHARS:
        raise PlatformPluginValidationError(f"{label}不能超过{MAX_PROMPT_CHARS}字符")
    fields = {
        field_name.split(".", 1)[0].split("[", 1)[0]
        for _, field_name, _, _ in Formatter().parse(template)
        if field_name
    }
    unknown = fields - allowed_fields
    if unknown:
        raise PlatformPluginValidationError(
            f"{label}包含不允许的模板字段：{'、'.join(sorted(unknown))}"
        )
    return template.strip()


def _bounded_text(value: object, label: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlatformPluginValidationError(f"{label}不能为空")
    normalized = value.strip()
    if len(normalized) > maximum:
        raise PlatformPluginValidationError(f"{label}不能超过{maximum}字符")
    return normalized


def _format_profile(profile: dict[str, Any]) -> str:
    labels = (
        ("name", "姓名"),
        ("email", "邮箱"),
        ("phone", "电话"),
        ("current_city", "所在城市"),
        ("education", "教育背景"),
        ("major", "专业"),
        ("graduation_year", "毕业年份"),
        ("years_of_experience", "工作年限"),
        ("notice_period", "到岗时间"),
        ("salary_expectation", "薪资期望"),
    )
    lines = [
        f"{label}：{str(profile[key]).strip()}"
        for key, label in labels
        if key in profile and str(profile[key]).strip()
    ]
    skills = profile.get("skills", [])
    if isinstance(skills, (list, tuple)):
        normalized_skills = [str(value).strip() for value in skills if str(value).strip()]
        if normalized_skills:
            lines.append(f"技能：{'、'.join(normalized_skills)}")
    return "\n".join(lines)


def _format_qa_bank(qa_bank: dict[str, str]) -> str:
    return "\n".join(
        f"问题：{question.strip()}\n已确认答案：{answer.strip()}"
        for question, answer in qa_bank.items()
        if question.strip() and answer.strip()
    )


def _parse_filter(value: object) -> PluginFilter:
    if not isinstance(value, dict):
        raise PlatformPluginValidationError("filters 中的项目必须是对象")
    key = _bounded_text(value.get("key"), "筛选项 key", 64)
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", key):
        raise PlatformPluginValidationError("筛选项 key 必须是 lowercase snake_case")
    options_value = value.get("options", [])
    if not isinstance(options_value, list) or len(options_value) > 100:
        raise PlatformPluginValidationError("筛选项 options 必须是不超过100项的列表")
    options: list[dict[str, str]] = []
    for option in options_value:
        if not isinstance(option, dict):
            raise PlatformPluginValidationError("筛选选项必须是对象")
        options.append(
            {
                "value": _bounded_text(option.get("value"), "筛选值", 128),
                "label": _bounded_text(option.get("label"), "筛选标签", 128),
            }
        )
    return PluginFilter(
        key=key,
        label=_bounded_text(value.get("label"), "筛选项标签", 128),
        type=str(value.get("type", "select")).strip() or "select",
        options=tuple(options),
        url_param=str(value.get("url_param", "")).strip(),
        default=str(value.get("default", "")).strip(),
    )


def parse_plugin(data: object, *, file_path: str, is_builtin: bool) -> PlatformPlugin:
    if not isinstance(data, dict):
        raise PlatformPluginValidationError("插件文件根节点必须是对象")
    missing = REQUIRED_FIELDS - set(data)
    if missing:
        raise PlatformPluginValidationError(f"插件缺少字段：{'、'.join(sorted(missing))}")
    name = _bounded_text(data.get("name"), "插件名", 64)
    if not PLUGIN_NAME_PATTERN.fullmatch(name):
        raise PlatformPluginValidationError("插件名必须是 lowercase snake_case，长度3到64")
    version = _bounded_text(data.get("version"), "插件版本", 64)
    if not VERSION_PATTERN.fullmatch(version):
        raise PlatformPluginValidationError("插件版本必须使用语义化版本，例如 1.0.0")

    countries_value = data.get("countries")
    if not isinstance(countries_value, list) or not countries_value:
        raise PlatformPluginValidationError("countries 必须是非空列表")
    countries = tuple(dict.fromkeys(str(value).upper().strip() for value in countries_value))
    unsupported_countries = set(countries) - SUPPORTED_COUNTRIES
    if unsupported_countries:
        raise PlatformPluginValidationError(
            f"当前候选人系统只启用国内岗位，不能声明：{'、'.join(sorted(unsupported_countries))}"
        )

    domains_value = data.get("allowed_domains")
    if not isinstance(domains_value, list) or not domains_value:
        raise PlatformPluginValidationError("allowed_domains 必须是非空列表")
    domains: list[str] = []
    for raw_domain in domains_value:
        domain = str(raw_domain).lower().strip().lstrip(".")
        if (
            not domain
            or "." not in domain
            or "/" in domain
            or ":" in domain
            or not re.fullmatch(r"[a-z0-9.-]+", domain)
            or ".." in domain
            or any(
                not label or label.startswith("-") or label.endswith("-")
                for label in domain.split(".")
            )
        ):
            raise PlatformPluginValidationError(f"平台域名无效：{raw_domain}")
        domains.append(domain[4:] if domain.startswith("www.") else domain)

    website = _bounded_text(data.get("website"), "平台官网", 2048)
    website_host = _https_host(website, required=True)
    if not any(
        website_host == domain or website_host.endswith(f".{domain}")
        for domain in domains
    ):
        raise PlatformPluginValidationError("website 不属于 allowed_domains")

    capabilities_value = data.get("capabilities")
    if not isinstance(capabilities_value, list) or not capabilities_value:
        raise PlatformPluginValidationError("capabilities 必须是非空列表")
    capabilities = tuple(
        dict.fromkeys(str(value).lower().strip() for value in capabilities_value)
    )
    unsupported_capabilities = set(capabilities) - SUPPORTED_CAPABILITIES
    if unsupported_capabilities:
        raise PlatformPluginValidationError(
            f"插件声明了不支持的能力：{'、'.join(sorted(unsupported_capabilities))}"
        )

    login_url = str(data.get("login_url", "")).strip()
    search_url = str(data.get("search_url", "")).strip()
    if search_url:
        _validate_prompt(search_url, COLLECTION_FIELDS, "search_url")
    for label, url in (("login_url", login_url), ("search_url", search_url)):
        if not url:
            continue
        sample = (
            url.replace("{title}", "python")
            .replace("{titles}", "python")
            .replace("{location}", "shanghai")
            .replace("{locations}", "shanghai")
            .replace("{max_jobs}", "10")
        )
        host = _https_host(sample, required=True)
        if not any(host == domain or host.endswith(f".{domain}") for domain in domains):
            raise PlatformPluginValidationError(f"{label} 不属于 allowed_domains")

    filters_value = data.get("filters", [])
    if not isinstance(filters_value, list) or len(filters_value) > 30:
        raise PlatformPluginValidationError("filters 必须是不超过30项的列表")
    filters = tuple(_parse_filter(value) for value in filters_value)
    if len({item.key for item in filters}) != len(filters):
        raise PlatformPluginValidationError("筛选项 key 不能重复")

    return PlatformPlugin(
        name=name,
        display_name=_bounded_text(data.get("display_name"), "显示名称", 100),
        version=version,
        author=_bounded_text(data.get("author"), "作者", 100),
        description=str(data.get("description", "")).strip()[:500],
        countries=countries,
        website=website,
        allowed_domains=tuple(dict.fromkeys(domains)),
        capabilities=capabilities,
        requires_login=bool(data.get("requires_login", False)),
        login_url=login_url,
        search_url=search_url,
        collection_prompt=_validate_prompt(
            data.get("collection_prompt"),
            COLLECTION_FIELDS,
            "collection_prompt",
        ),
        apply_prompt=_validate_prompt(
            data.get("apply_prompt"),
            APPLY_FIELDS,
            "apply_prompt",
        ),
        filters=filters,
        is_builtin=is_builtin,
        file_path=file_path,
    )


def default_community_directory() -> Path:
    if configured_root := os.environ.get("AI_CAREER_AGENT_DATA_ROOT", "").strip():
        return Path(configured_root) / "candidate_platform_plugins"
    base = Path(os.environ.get("LOCALAPPDATA", Path.cwd() / "work"))
    return base / "ai_career_agent" / "candidate_platform_plugins"


class PlatformPluginRegistry:
    """Load built-in and user-imported declarative platform plugins."""

    def __init__(
        self,
        *,
        builtin_directory: Path | None = None,
        community_directory: Path | None = None,
    ) -> None:
        self.builtin_directory = builtin_directory or Path(__file__).parent / "plugins"
        self.community_directory = community_directory or default_community_directory()
        self._plugins: dict[str, PlatformPlugin] = {}
        self._warnings: list[str] = []
        self.reload()

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(self._warnings)

    @property
    def state_path(self) -> Path:
        return self.community_directory / "plugin_state.json"

    def _load_file(self, path: Path, *, is_builtin: bool) -> PlatformPlugin:
        if path.stat().st_size > MAX_PLUGIN_BYTES:
            raise PlatformPluginValidationError(
                f"插件文件不能超过{MAX_PLUGIN_BYTES // 1024}KB"
            )
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return parse_plugin(data, file_path=str(path), is_builtin=is_builtin)

    def reload(self) -> None:
        self._plugins.clear()
        self._warnings.clear()
        for is_builtin, directory in (
            (True, self.builtin_directory),
            (False, self.community_directory),
        ):
            if not directory.exists():
                continue
            for path in sorted((*directory.glob("*.yaml"), *directory.glob("*.yml"))):
                try:
                    plugin = self._load_file(path, is_builtin=is_builtin)
                    if plugin.name in self._plugins:
                        self._warnings.append(f"{path.name}：插件名重复，已忽略")
                        continue
                    self._plugins[plugin.name] = plugin
                except (OSError, yaml.YAMLError, PlatformPluginValidationError) as exc:
                    self._warnings.append(f"{path.name}：{exc}")
        if self.state_path.exists():
            try:
                states = json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                states = {}
                self._warnings.append("plugin_state.json：状态文件无效，已使用默认状态")
            if isinstance(states, dict):
                for name, enabled in states.items():
                    if name in self._plugins and isinstance(enabled, bool):
                        self._plugins[name] = replace(
                            self._plugins[name],
                            enabled=enabled,
                        )

    def get_all(self) -> list[PlatformPlugin]:
        return list(self._plugins.values())

    def get_enabled(self) -> list[PlatformPlugin]:
        return [plugin for plugin in self._plugins.values() if plugin.enabled]

    def get(self, name: str) -> PlatformPlugin | None:
        return self._plugins.get(name.strip())

    def resolve_url(self, value: str) -> PlatformPlugin | None:
        matches = [plugin for plugin in self.get_enabled() if plugin.supports_url(value)]
        if not matches:
            return None
        matches.sort(key=lambda plugin: max(map(len, plugin.allowed_domains)), reverse=True)
        return matches[0]

    def validate_file(self, source_path: Path) -> PlatformPlugin:
        source = source_path.resolve(strict=True)
        if source.suffix.lower() not in {".yaml", ".yml"}:
            raise PlatformPluginValidationError("插件必须是 .yaml 或 .yml 文件")
        return self._load_file(source, is_builtin=False)

    def import_plugin(self, source_path: Path) -> PlatformPlugin:
        plugin = self.validate_file(source_path)
        existing = self._plugins.get(plugin.name)
        if existing and existing.is_builtin:
            raise PlatformPluginValidationError("不能覆盖内置插件")
        self.community_directory.mkdir(parents=True, exist_ok=True)
        destination = self.community_directory / f"{plugin.name}.yaml"
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{plugin.name}.",
            suffix=".tmp",
            dir=self.community_directory,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
        try:
            shutil.copyfile(source_path, temporary_path)
            os.replace(temporary_path, destination)
        finally:
            temporary_path.unlink(missing_ok=True)
        self.reload()
        imported = self.get(plugin.name)
        if imported is None:
            raise PlatformPluginValidationError("插件复制后未能重新加载")
        return imported

    def set_enabled(self, name: str, enabled: bool) -> PlatformPlugin:
        plugin = self.get(name)
        if plugin is None:
            raise PlatformPluginValidationError("插件不存在")
        self.community_directory.mkdir(parents=True, exist_ok=True)
        states = {item.name: item.enabled for item in self.get_all()}
        states[name] = bool(enabled)
        self.state_path.write_text(
            json.dumps(states, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.reload()
        return self.get(name) or plugin
