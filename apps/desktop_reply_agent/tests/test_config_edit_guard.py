from __future__ import annotations

from desktop_reply_agent.config_edit_guard import (
    ConfigEditGuard,
    UnsavedChangesDecision,
)


def test_guard_detects_changes_and_resets_after_save() -> None:
    guard = ConfigEditGuard()
    guard.mark_saved({"profile": "微信", "interval": "3"})

    assert guard.is_dirty({"profile": "微信", "interval": "3"}) is False
    assert guard.is_dirty({"profile": "微信", "interval": "5"}) is True

    guard.mark_saved({"profile": "微信", "interval": "5"})

    assert guard.is_dirty({"profile": "微信", "interval": "5"}) is False


def test_forced_dirty_covers_new_unsaved_profile() -> None:
    guard = ConfigEditGuard()
    state = {"conversation": "same-visible-values"}
    guard.mark_saved(state)

    guard.mark_dirty()

    assert guard.is_dirty(state) is True


def test_cancel_blocks_transition_without_saving() -> None:
    guard = ConfigEditGuard()
    guard.mark_saved({"interval": "3"})
    save_calls = 0

    def save() -> bool:
        nonlocal save_calls
        save_calls += 1
        return True

    allowed = guard.allow_transition(
        {"interval": "5"}, UnsavedChangesDecision.CANCEL, save
    )

    assert allowed is False
    assert save_calls == 0


def test_discard_allows_transition_without_saving() -> None:
    guard = ConfigEditGuard()
    guard.mark_saved({"interval": "3"})
    save_calls = 0

    def save() -> bool:
        nonlocal save_calls
        save_calls += 1
        return True

    allowed = guard.allow_transition(
        {"interval": "5"}, UnsavedChangesDecision.DISCARD, save
    )

    assert allowed is True
    assert save_calls == 0


def test_save_result_controls_transition() -> None:
    guard = ConfigEditGuard()
    guard.mark_saved({"interval": "3"})

    assert (
        guard.allow_transition(
            {"interval": "5"}, UnsavedChangesDecision.SAVE, lambda: True
        )
        is True
    )
    assert (
        guard.allow_transition(
            {"interval": "5"}, UnsavedChangesDecision.SAVE, lambda: False
        )
        is False
    )


def test_clean_form_never_invokes_save_callback() -> None:
    guard = ConfigEditGuard()
    state = {"interval": "3"}
    guard.mark_saved(state)

    def unexpected_save() -> bool:
        raise AssertionError("clean form should not invoke save")

    assert (
        guard.allow_transition(state, UnsavedChangesDecision.SAVE, unexpected_save)
        is True
    )
