from desktop_reply_agent.models import ChatMessage, MessageDirection
from desktop_reply_agent.tracker import StableIncomingTracker


def message(direction: MessageDirection, text: str, top: int = 0) -> ChatMessage:
    return ChatMessage(direction, text, 10, top, 100, top + 20)


def test_tracker_emits_incoming_only_after_required_stable_scans() -> None:
    tracker = StableIncomingTracker(required_scans=2)
    transcript = [
        message(MessageDirection.OTHER, "方便聊一下吗？"),
        message(MessageDirection.SYSTEM, "18:30", top=30),
    ]

    assert tracker.observe(transcript) is None
    stable = tracker.observe(transcript)
    assert stable is not None
    assert stable.message.text == "方便聊一下吗？"
    assert stable.incoming is stable.message
    assert stable.stable_scans == 2
    assert stable.fingerprint
    assert tracker.observe(transcript) is None


def test_tracker_resets_after_self_message_and_allows_new_context() -> None:
    tracker = StableIncomingTracker(required_scans=2)
    first = [message(MessageDirection.OTHER, "好的")]
    assert tracker.observe(first) is None
    assert tracker.observe(first) is not None

    with_reply = first + [message(MessageDirection.SELF, "没问题", top=30)]
    assert tracker.observe(with_reply) is None
    assert tracker.consecutive_scans == 0

    repeated_later = with_reply + [message(MessageDirection.OTHER, "好的", top=60)]
    assert tracker.observe(repeated_later) is None
    stable = tracker.observe(repeated_later)
    assert stable is not None
    assert stable.message.top == 60


def test_tracker_rejects_invalid_threshold() -> None:
    try:
        StableIncomingTracker(required_scans=0)
    except ValueError as error:
        assert "required_scans" in str(error)
    else:
        raise AssertionError("invalid threshold should fail")
