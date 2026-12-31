"""Browser and desktop keys said in words: "go back", "refresh", "new tab",
"next tab", "show desktop" are one key press each, with no model call."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from flitli.screen import instant, reflex
from flitli.screen.instant import Win

from test_instant import ONE, FakeDesk


def desk():
    return FakeDesk(ONE, [Win(1, "Chrome", (0, 0, 800, 600))])


@pytest.mark.parametrize("action,key", sorted(instant.NAV_KEYS.items()))
def test_each_action_is_one_key_press(action, key):
    d = desk()
    r = instant.do(action, None, d)
    assert r.ok and r.said == instant.NAV_SAID[action]
    assert [(s.kind, s.value) for s in d.applied] == [("key", key)]


def test_every_key_is_a_safe_one():
    for key in instant.NAV_KEYS.values():
        assert key in reflex.SAFE_KEYS
        assert "w" not in key.split("+") and "f4" not in key  # nothing that closes a tab or window


def test_the_talker_can_call_them():
    for action in instant.NAV_KEYS:
        assert action in instant.TOOL["parameters"]["properties"]["action"]["enum"]
        assert instant.call_tool({"action": action}, desk()) == instant.NAV_SAID[action]


@pytest.mark.parametrize("said,action", [
    ("go back", "go_back"), ("Go back.", "go_back"), ("previous page", "go_back"), ("go forward", "go_forward"),
    ("refresh", "reload"), ("refresh the page", "reload"), ("reload page", "reload"),
    ("new tab", "new_tab"), ("open a new tab", "new_tab"), ("open new tab please", "new_tab"),
    ("next tab", "next_tab"), ("switch to the next tab", "next_tab"), ("previous tab", "previous_tab"),
    ("show desktop", "show_desktop"), ("show me the desktop", "show_desktop"),
    ("peeche jao", "go_back"), ("पीछे जाओ", "go_back"), ("aage jao", "go_forward"),
    ("page refresh karo", "reload"), ("रिफ्रेश करो", "reload"), ("naya tab kholo", "new_tab"), ("नया टैब खोलो", "new_tab"),
    ("agla tab", "next_tab"), ("pichla tab", "previous_tab"), ("desktop dikhao", "show_desktop"),
    ("પાછળ જાઓ", "go_back"), ("રિફ્રેશ કરો", "reload"), ("નવું ટેબ ખોલો", "new_tab"), ("ડેસ્કટોપ બતાવો", "show_desktop"),
])
def test_phrases(said, action):
    r = reflex.match(said)
    assert r is not None and r.kind == "instant" and r.action == action and r.target == ""


@pytest.mark.parametrize("said", [
    "go back to chrome", "switch back to chrome",  # still a switch to the app
])
def test_going_back_to_an_app_is_still_a_switch(said):
    r = reflex.match(said)
    assert r is not None and r.action == "switch_to" and r.target == "chrome"


@pytest.mark.parametrize("said", [
    "go back and open notepad", "close this tab", "close the tab", "forward this mail to priya",
    "open the last tab i closed", "refresh my email and read the new ones",
])
def test_longer_tasks_and_closing_go_to_the_agent(said):
    r = reflex.match(said)
    assert r is None or r.action not in instant.NAV_KEYS


def test_a_tab_is_never_taken_for_an_app(monkeypatch):
    from flitli.screen import open_app

    tabby = open_app.Index([open_app.App("new tab", "newtab.exe"), open_app.App("tabby", "tabby.exe")])
    monkeypatch.setattr(open_app, "_index", tabby)
    assert reflex.match("open a new tab").action == "new_tab"
    assert reflex.match("open tabby").action == "open_app"


def test_not_done_while_still_talking():
    """New tab or show desktop on half-heard words could be wrong: never early."""
    for said in ("new tab", "go back", "show desktop", "refresh"):
        assert reflex.early(said) is None


class FakeInput:
    pressed: list[str] = []

    def press(self, combo):
        FakeInput.pressed.append(combo)


@pytest.mark.parametrize("platform,action,key", [
    ("darwin", "go_back", "cmd+["), ("darwin", "go_forward", "cmd+]"), ("darwin", "reload", "cmd+r"),
    ("darwin", "new_tab", "cmd+t"), ("darwin", "next_tab", "ctrl+tab"),
    ("linux", "go_back", "alt+left"), ("linux", "reload", "f5"), ("linux", "previous_tab", "ctrl+shift+tab"),
])
def test_mac_and_linux_keys(monkeypatch, platform, action, key):
    from flitli.screen import portable

    FakeInput.pressed = []
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(portable, "Input", FakeInput)
    r = instant.do(action)
    assert r.ok and r.said == instant.NAV_SAID[action] and FakeInput.pressed == [key]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_show_desktop_is_left_to_the_agent_off_windows(monkeypatch, platform):
    from flitli.screen import portable

    FakeInput.pressed = []
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(portable, "Input", FakeInput)
    r = instant.do("show_desktop")
    assert not r.ok and FakeInput.pressed == []


def test_windows_knows_every_key_name():
    from flitli.screen.control import key_codes

    for key in instant.NAV_KEYS.values():
        assert key_codes(key)  # every key name is one Windows knows
