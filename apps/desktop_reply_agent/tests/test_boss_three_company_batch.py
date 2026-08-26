from __future__ import annotations

import json

import pytest

from desktop_reply_agent.boss_three_company_batch import (
    bind_stable_action_fingerprint,
    describe_batch_failure,
    load_boss_batch_plan,
    require_official_exact_job_url,
    resolve_verified_action_mode,
    stable_external_action_fingerprint,
)


def test_batch_failure_never_collapses_to_none() -> None:
    assert describe_batch_failure(KeyError(None)).startswith("KeyError:")


def _write_plan(tmp_path, entries, *, entry_count=None, message_texts=None):
    messages = tmp_path / "messages"
    messages.mkdir()
    for index in range(1, len(entries) + 1):
        text = (
            message_texts[index - 1]
            if message_texts is not None
            else f"message {index}"
        )
        (messages / f"{index}.txt").write_text(text, encoding="utf-8")
    payload = {
        "schemaVersion": 1,
        "batchId": "batch-1",
        "restartPolicy": "new_explicit_batch_may_restart_prewrite_failures_only",
        "entries": entries,
    }
    if entry_count is not None:
        payload["entryCount"] = entry_count
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    return plan


def _entries():
    return [
        {
            "sequence": index,
            "opportunityId": f"job-{index}",
            "companyName": f"company-{index}",
            "jobTitle": f"job title {index}",
            "actionMode": "message_only" if index == 1 else "apply_then_message",
            "messageFile": f"messages/{index}.txt",
        }
        for index in range(1, 4)
    ]


def test_plan_requires_exact_three_company_serial_shape(tmp_path) -> None:
    plan = load_boss_batch_plan(
        _write_plan(tmp_path, _entries()),
        workspace_root=tmp_path,
    )

    assert [item.sequence for item in plan.entries] == [1, 2, 3]
    assert [item.action_mode for item in plan.entries] == [
        "message_only",
        "apply_then_message",
        "apply_then_message",
    ]


def test_plan_rejects_duplicate_company(tmp_path) -> None:
    entries = _entries()
    entries[2]["companyName"] = entries[1]["companyName"]

    with pytest.raises(ValueError, match="duplicate"):
        load_boss_batch_plan(_write_plan(tmp_path, entries), workspace_root=tmp_path)


def test_plan_accepts_five_new_companies_and_preserves_message_paragraphs(tmp_path) -> None:
    entries = [
        {
            "sequence": index,
            "opportunityId": f"fresh-job-{index}",
            "companyName": f"fresh-company-{index}",
            "jobTitle": f"fresh title {index}",
            "actionMode": "apply_then_message",
            "messageFile": f"messages/{index}.txt",
        }
        for index in range(1, 6)
    ]
    messages = [f"第一段 {index}\n\n第二段 {index}" for index in range(1, 6)]

    plan = load_boss_batch_plan(
        _write_plan(
            tmp_path,
            entries,
            entry_count=5,
            message_texts=messages,
        ),
        workspace_root=tmp_path,
    )

    assert len(plan.entries) == 5
    assert all(item.action_mode == "apply_then_message" for item in plan.entries)
    assert plan.entries[0].message == "第一段 1\n\n第二段 1"


def test_stable_action_identity_survives_campaign_and_draft_refresh() -> None:
    left = {
        "previewId": "old",
        "approvalBinding": {
            "opportunityId": "job-2",
            "expectedActionKind": "application",
            "automationCampaignId": "campaign-a",
            "draftVersion": 1,
            "accessRequestFingerprint": "dynamic-a",
        },
    }
    right = {
        "previewId": "old",
        "approvalBinding": {
            "opportunityId": "job-2",
            "expectedActionKind": "application",
            "automationCampaignId": "campaign-b",
            "draftVersion": 9,
            "accessRequestFingerprint": "dynamic-b",
        },
    }

    rebound_left = bind_stable_action_fingerprint(
        left,
        opportunity_id="job-2",
        action_kind="application",
    )
    rebound_right = bind_stable_action_fingerprint(
        right,
        opportunity_id="job-2",
        action_kind="application",
    )

    assert (
        rebound_left["approvalBinding"]["accessRequestFingerprint"]
        == rebound_right["approvalBinding"]["accessRequestFingerprint"]
        == stable_external_action_fingerprint("job-2", "application")
    )
    assert rebound_left["previewId"] != "old"
    assert rebound_right["previewId"] != "old"


def test_hr_message_identity_changes_only_when_exact_text_changes() -> None:
    first = stable_external_action_fingerprint(
        "job-2", "hr_message", message="hello world"
    )
    same = stable_external_action_fingerprint(
        "job-2", "hr_message", message=" hello   world "
    )
    changed = stable_external_action_fingerprint(
        "job-2", "hr_message", message="different"
    )

    assert first == same
    assert changed != first


def test_exact_contact_state_never_repeats_an_existing_application() -> None:
    assert resolve_verified_action_mode(
        "apply_then_message",
        already_contacted=True,
        new_contact_available=False,
    ) == "message_only_existing_contact"
    assert resolve_verified_action_mode(
        "apply_then_message",
        already_contacted=False,
        new_contact_available=True,
    ) == "apply_then_message"
    with pytest.raises(ValueError, match="neither"):
        resolve_verified_action_mode(
            "apply_then_message",
            already_contacted=False,
            new_contact_available=False,
        )


def test_exact_job_url_accepts_the_official_bare_boss_host() -> None:
    require_official_exact_job_url(
        "https://zhipin.com/job_detail/6adc153533d330020nB439y0E1dZ.html"
    )
