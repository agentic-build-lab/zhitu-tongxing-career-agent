from desktop_reply_agent.automation_hotkey import AutomationPauseState


def test_pause_state_toggles_and_can_resume() -> None:
    state = AutomationPauseState()
    assert state.paused is False
    assert state.toggle() is True
    assert state.paused is True
    assert state.toggle() is False
    state.toggle()
    state.resume()
    assert state.paused is False
