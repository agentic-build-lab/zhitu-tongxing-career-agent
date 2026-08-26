from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys


def main() -> int:
    project_root = Path(__file__).resolve().parents[4]
    venv_python = project_root / "work" / ".venv" / "Scripts" / "python.exe"
    python = str(venv_python) if venv_python.exists() else sys.executable
    env = os.environ.copy()
    sources = (
        project_root / "apps" / "desktop_reply_agent" / "src",
        project_root / "apps" / "browser_companion_native_host" / "src",
    )
    env["PYTHONPATH"] = os.pathsep.join(str(path) for path in sources)
    completed = subprocess.run(
        [python, "-m", "browser_companion_native_host.codex_cli", *sys.argv[1:]],
        cwd=project_root,
        env=env,
        check=False,
    )
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
