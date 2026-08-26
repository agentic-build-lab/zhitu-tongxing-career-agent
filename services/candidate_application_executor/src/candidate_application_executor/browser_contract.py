from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping
import os


PROJECT_BROWSER_APP_NAME = "desktop_reply_agent"
BOSS_ADAPTER_ID = "boss_jobs"
BOSS_DIRECT_CONNECTION_ARGUMENT = "--no-proxy-server"

_FORBIDDEN_LAUNCH_ARGUMENT_MARKERS = (
    "automationcontrolled",
    "stealth",
    "fingerprint",
    "--proxy-server=",
    "--host-resolver-rules=",
    "--user-agent=",
    "--ignore-certificate-errors",
    "--disable-web-security",
)


def owner_login_profile_directory(
    environment: Mapping[str, str] | None = None,
    *,
    home_directory: Path | None = None,
) -> Path:
    """Return the exact persistent profile root used by BrowserRuntime owner login."""

    values = os.environ if environment is None else environment
    local_app_data = values.get("LOCALAPPDATA", "").strip()
    app_data = (
        Path(local_app_data) / PROJECT_BROWSER_APP_NAME
        if local_app_data
        else (home_directory or Path.home()) / f".{PROJECT_BROWSER_APP_NAME}"
    )
    return app_data / "browser_runtime" / "profiles" / BOSS_ADAPTER_ID


def resolve_owner_login_profile_directory(requested: Path | None) -> Path:
    """Fail closed if a caller tries to select a second BOSS browser profile."""

    expected = owner_login_profile_directory().resolve()
    if requested is None:
        return expected
    supplied = requested.expanduser().resolve()
    if os.path.normcase(str(supplied)) != os.path.normcase(str(expected)):
        raise ValueError(
            "BOSS executor profile must be the project owner-login profile: "
            f"{expected}"
        )
    return expected


def system_chrome_executable(
    environment: Mapping[str, str] | None = None,
) -> Path:
    """Resolve system Chrome in the same order as the project owner-login runtime."""

    values = os.environ if environment is None else environment
    candidates = (
        ("ProgramFiles", "Google/Chrome/Application/chrome.exe"),
        ("ProgramFiles(x86)", "Google/Chrome/Application/chrome.exe"),
        ("LOCALAPPDATA", "Google/Chrome/Application/chrome.exe"),
    )
    for environment_name, relative_path in candidates:
        root = values.get(environment_name, "").strip()
        if not root:
            continue
        candidate = Path(root) / relative_path
        if candidate.is_file():
            return candidate.resolve()
    raise RuntimeError("System Chrome was not found; the BOSS executor stays closed")


def ordinary_direct_browser_profile_kwargs(
    profile_directory: Path,
    *,
    allowed_domains: list[str],
) -> dict[str, Any]:
    """Build a local, direct Chrome profile without browser-use anti-detection flags.

    ``executable_path`` is deliberately bound only after BrowserSession has copied
    this model. browser-use 0.12.9 otherwise copies a system-Chrome profile into a
    temporary directory, which would split it from the owner-login profile.
    """

    return {
        "user_data_dir": str(profile_directory.expanduser().resolve()),
        "headless": False,
        "allowed_domains": allowed_domains,
        "block_ip_addresses": True,
        "keep_alive": True,
        "enable_default_extensions": False,
        "captcha_solver": False,
        "accept_downloads": False,
        "is_local": True,
        "use_cloud": False,
        "proxy": None,
        "disable_security": False,
        "deterministic_rendering": False,
        "chromium_sandbox": True,
        "args": [BOSS_DIRECT_CONNECTION_ARGUMENT],
        # browser-use 0.12.9 defaults include
        # --disable-blink-features=AutomationControlled. Remove all of its
        # opinionated defaults and retain only the ordinary direct setting above.
        "ignore_default_args": True,
    }


def bind_and_validate_system_chrome(
    browser_profile: Any,
    *,
    profile_directory: Path,
    chrome_executable: Path,
) -> None:
    """Late-bind Chrome, then assert the session did not gain stealth/proxy flags."""

    expected_profile = profile_directory.expanduser().resolve()
    actual_profile = Path(browser_profile.user_data_dir).expanduser().resolve()
    if os.path.normcase(str(actual_profile)) != os.path.normcase(str(expected_profile)):
        raise RuntimeError(
            "browser-use replaced the project BOSS profile; executor launch is blocked"
        )

    # See ordinary_direct_browser_profile_kwargs: assigning after BrowserSession
    # construction preserves the exact persistent owner-login directory.
    browser_profile.executable_path = chrome_executable.expanduser().resolve()

    if browser_profile.proxy is not None:
        raise RuntimeError("BOSS executor proxy configuration is forbidden")
    if browser_profile.use_cloud:
        raise RuntimeError("BOSS executor cloud browser configuration is forbidden")
    if browser_profile.disable_security or browser_profile.deterministic_rendering:
        raise RuntimeError("BOSS executor security/fingerprint overrides are forbidden")
    if browser_profile.user_agent is not None:
        raise RuntimeError("BOSS executor user-agent spoofing is forbidden")

    arguments = [str(value) for value in browser_profile.get_args()]
    normalized = "\n".join(arguments).casefold()
    forbidden = [
        marker
        for marker in _FORBIDDEN_LAUNCH_ARGUMENT_MARKERS
        if marker.casefold() in normalized
    ]
    if forbidden:
        raise RuntimeError(
            "BOSS executor launch contains forbidden anti-detection/security flags: "
            + ", ".join(forbidden)
        )
    if arguments.count(BOSS_DIRECT_CONNECTION_ARGUMENT) != 1:
        raise RuntimeError("BOSS executor must use exactly one ordinary direct connection flag")
