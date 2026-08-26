from __future__ import annotations

from pathlib import Path


def test_browser_runner_allows_only_one_failure_before_stopping() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "candidate_application_executor"
        / "browser_use_runner.py"
    ).read_text(encoding="utf-8")

    assert "max_failures=1" in source
    assert "max_failures=3" not in source
    for marker in (
        "403",
        "code=32",
        "验证码",
        "真人验证",
        "访问限制",
    ):
        assert marker in source
