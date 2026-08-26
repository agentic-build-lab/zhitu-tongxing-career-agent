from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

import uvicorn

from .http_application import create_http_application
from .runtime_config import (
    ACCESS_TOKEN_ENVIRONMENT_VARIABLE,
    CareerAgentApiSettings,
    DEFAULT_HOST,
    DEFAULT_PORT,
    default_career_database_path,
    generate_access_token,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="启动本地AI职业代理API")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--career-database",
        type=Path,
        default=default_career_database_path(),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configured_token = os.getenv(ACCESS_TOKEN_ENVIRONMENT_VARIABLE, "").strip()
    access_token = configured_token or generate_access_token()
    settings = CareerAgentApiSettings(
        career_database_path=args.career_database,
        access_token=access_token,
        host=args.host,
        port=args.port,
    )
    try:
        settings.validate()
    except ValueError as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 2
    if not configured_token:
        print("本次启动生成了临时访问令牌；服务重启后会变化。")
        print(f"访问令牌：{access_token}")
        print(
            f"如需固定令牌，请设置环境变量 {ACCESS_TOKEN_ENVIRONMENT_VARIABLE}。"
        )
    print(f"职业代理API：http://{settings.host}:{settings.port}")
    print(f"接口文档：http://{settings.host}:{settings.port}/docs")
    print("安全状态：仅本机访问；真实投递与真实发送接口未开放。")
    uvicorn.run(
        create_http_application(settings=settings),
        host=settings.host,
        port=settings.port,
        workers=1,
        log_level="info",
        access_log=False,
        proxy_headers=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
