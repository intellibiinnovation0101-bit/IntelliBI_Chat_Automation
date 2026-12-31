"""30-Dec-2026: with the first-use notice not required (the live setting), changing any chat setting must not bring the
"I understand and agree" window up: the answer to a settings change shows the notice as accepted, exactly as the
sign-in answer does, and nothing is recorded as an agreement. With the notice required, nothing changes."""
from chat.service import ChatService
from chat.store import Store


def test_settings_change_keeps_the_notice_waived_when_it_is_not_required():
    s = ChatService(Store(":memory:"), notice_required=False)
    assert s.prefs("E1")["notice"] == 1
    for change in ({"sound": False}, {"dnd": True}, {"preview": "sender"}, {"badge_only": True}):
        assert s.set_prefs("E1", change)["notice"] == 1
    assert s.prefs("E1", waive=False)["notice"] == 0                    # no agreement was recorded
    p = s.prefs("E1")
    assert (p["sound"], p["dnd"], p["preview"], p["badge_only"]) == (False, True, "sender", True)


def test_a_required_notice_is_still_asked_until_it_is_accepted():
    s = ChatService(Store(":memory:"), notice_required=True)
    assert s.set_prefs("E1", {"sound": False})["notice"] == 0
    assert s.set_prefs("E1", {"notice": True})["notice"] > 1 and s.prefs("E1")["notice"] > 1
