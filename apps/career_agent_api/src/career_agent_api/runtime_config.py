from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import os
from pathlib import Path
import secrets

from desktop_reply_agent.config import app_data_directory


ACCESS_TOKEN_ENVIRONMENT_VARIABLE = "CAREER_AGENT_API_TOKEN"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def default_career_database_path() -> Path:
    return app_data_directory() / "career_center.sqlite3"


def generate_access_token() -> str:
    return secrets.token_urlsafe(32)


def _is_loopback_host(host: str) -> bool:
    normalized = host.strip().casefold()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class CareerAgentApiSettings:
    career_database_path: Path
    access_token: str
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT

    def validate(self) -> None:
        if not _is_loopback_host(self.host):
            raise ValueError("职业代理API只允许监听本机回环地址")
        if not 1 <= self.port <= 65535:
            raise ValueError("职业代理API端口必须在1到65535之间")
        if len(self.access_token.strip()) < 24:
            raise ValueError("职业代理API访问令牌至少需要24个字符")

    @classmethod
    def from_environment(cls) -> "CareerAgentApiSettings":
        token = os.getenv(ACCESS_TOKEN_ENVIRONMENT_VARIABLE, "").strip()
        if not token:
            token = generate_access_token()
        settings = cls(
            career_database_path=default_career_database_path(),
            access_token=token,
        )
        settings.validate()
        return settings
