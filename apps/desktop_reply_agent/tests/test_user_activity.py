from types import SimpleNamespace

from desktop_reply_agent.user_activity import UserActivityGuard


class FakeDesktop:
    def __init__(self) -> None:
        self.x = 100
        self.y = 100

    def position(self):
        return SimpleNamespace(x=self.x, y=self.y)


def test_mouse_movement_restarts_idle_wait_but_bot_position_can_be_recorded() -> None:
    desktop = FakeDesktop()
    clock = [0.0]
    guard = UserActivityGuard(
        idle_seconds=5,
        desktop=desktop,
        monotonic=lambda: clock[0],
    )

    clock[0] = 6
    assert guard.is_idle() is True
    desktop.x = 120
    assert guard.is_idle() is False
    clock[0] = 12
    assert guard.is_idle() is True

    desktop.x = 140
    guard.record_automation_pointer_position()
    assert guard.is_idle() is True
