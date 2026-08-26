from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from candidate_application_executor.safety import (
    classify_external_action,
    final_control_candidates,
    page_snapshot,
)


FIXTURES = Path(__file__).with_name("fixtures")
TRACKED_TAGS = frozenset({"button", "input", "textarea", "select"})


@dataclass
class ReplayNode:
    tag_name: str
    label: str
    backend_node_id: int
    attributes: dict[str, str] = field(default_factory=dict)
    xpath: str = ""
    node_value: str = ""

    def get_meaningful_text_for_llm(self) -> str:
        return self.label


class FixtureParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.nodes: list[ReplayNode] = []
        self.title = ""
        self._open_node: ReplayNode | None = None
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:
        attributes = {str(key): str(value or "") for key, value in attrs}
        if tag == "title":
            self._in_title = True
        if tag not in TRACKED_TAGS:
            return
        node = ReplayNode(
            tag_name=tag,
            label=attributes.get("aria-label", ""),
            backend_node_id=len(self.nodes) + 1,
            attributes=attributes,
            xpath=f"html/body/{tag}[{len(self.nodes) + 1}]",
        )
        self.nodes.append(node)
        if tag in {"button", "textarea", "select"}:
            self._open_node = node

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if self._open_node and self._open_node.tag_name == tag:
            self._open_node = None

    def handle_data(self, data: str) -> None:
        value = " ".join(data.split())
        if not value:
            return
        if self._in_title:
            self.title += value
        if self._open_node is not None:
            self._open_node.label = " ".join(
                part for part in (self._open_node.label, value) if part
            )
            if self._open_node.tag_name in {"textarea", "select"}:
                self._open_node.attributes["value"] = value


def _replay(name: str, url: str):
    parser = FixtureParser()
    parser.feed((FIXTURES / name).read_text(encoding="utf-8"))
    selector_map = {
        index: node for index, node in enumerate(parser.nodes, start=1)
    }
    controls = final_control_candidates(selector_map)
    snapshot = page_snapshot(
        current_url=url,
        page_title=parser.title,
        selector_map=selector_map,
        final_controls=controls,
    )
    return parser, controls, snapshot


def test_application_fixture_has_one_guarded_application_action() -> None:
    parser, controls, snapshot = _replay(
        "boss_application_page.html",
        "https://www.zhipin.com/job_detail/offline_fixture.html",
    )

    assert parser.title == "脱敏示例公司 - AI应用工程师"
    assert len(controls) == 1
    assert controls[0]["label"] == "投递简历"
    assert (
        classify_external_action(
            label=controls[0]["label"],
            attributes=controls[0]["attributes"],
        )
        == "application"
    )
    assert "demo@example.com" not in str(snapshot)
    assert len(snapshot["pageSnapshotHash"]) == 64


def test_chat_fixture_has_one_guarded_hr_message_action() -> None:
    _, controls, snapshot = _replay(
        "boss_chat_page.html",
        "https://www.zhipin.com/web/geek/chat",
    )

    assert len(controls) == 1
    assert (
        classify_external_action(
            label=controls[0]["label"],
            attributes=controls[0]["attributes"],
        )
        == "hr_message"
    )
    assert "您好，我对该岗位感兴趣。" not in str(snapshot)
