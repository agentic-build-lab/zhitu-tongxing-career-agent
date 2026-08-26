from __future__ import annotations

import os
from pathlib import Path

from desktop_reply_agent.config import app_data_directory


CAREER_DATABASE_ENVIRONMENT_VARIABLE = "CAREER_AGENT_DATABASE"


def career_database_path() -> Path:
    configured = os.getenv(CAREER_DATABASE_ENVIRONMENT_VARIABLE, "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return app_data_directory() / "career_center.sqlite3"
