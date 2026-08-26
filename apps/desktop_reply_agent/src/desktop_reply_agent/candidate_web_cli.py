from __future__ import annotations

import argparse
import webbrowser
from pathlib import Path

from .candidate_web_server import CandidateWebServer
from .career_ai import CareerAiService
from .career_store import CareerRepository
from .config import ApiKeyStore, ConfigRepository


def main() -> None:
    parser = argparse.ArgumentParser(description="AI 求职智能体 Web 工作台")
    parser.add_argument("--port", type=int, default=4328)
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--static-root", default="")
    arguments = parser.parse_args()
    static_root = (
        Path(arguments.static_root)
        if arguments.static_root
        else Path(__file__).resolve().parents[2] / "web_frontend" / "dist"
    )
    server = CandidateWebServer(
        CareerRepository(),
        static_root=static_root,
        port=arguments.port,
        model_service=CareerAiService(ConfigRepository(), ApiKeyStore()),
    )
    host, port = server.address
    url = f"http://{host}:{port}"
    if arguments.open_browser:
        webbrowser.open(url)
    print(f"Candidate web workspace: {url}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()


if __name__ == "__main__":
    main()
