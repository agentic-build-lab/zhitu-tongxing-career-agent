from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace


def _load_script_module():
    script_path = (
        Path(__file__).resolve().parents[3]
        / "scripts"
        / "inspect_boss_visible_chat.py"
    )
    spec = spec_from_file_location("inspect_boss_visible_chat", script_path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prefers_real_message_row_over_contact_search_hint() -> None:
    module = _load_script_module()
    search_hint = SimpleNamespace(
        name="郝先生 世纪互联 招聘经理 职位: AI技术工程师"
    )
    conversation = SimpleNamespace(
        name="14:31 郝先生 世纪互联 招聘经理 简历.docx"
    )

    assert module._prefer_real_conversation_rows(
        [search_hint, conversation]
    ) == [conversation]


def test_keeps_candidates_when_no_message_row_has_time_prefix() -> None:
    module = _load_script_module()
    candidates = [SimpleNamespace(name="郝先生 世纪互联 AI技术工程师")]

    assert module._prefer_real_conversation_rows(candidates) == candidates
