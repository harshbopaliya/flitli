""""Take a screenshot" by voice: one key press that saves the whole screen,
with no model call."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from flitli.live import _has_stop_word
from flitli.screen import instant, reflex
from flitli.screen.control import key_codes
from flitli.screen.instant import Win

from test_instant import ONE, FakeDesk


def test_windows_saves_it_with_win_and_print_screen():
    d = FakeDesk(ONE, [Win(1, "Chrome", (0, 0, 800, 600))])
    r = instant.do("screenshot", None, d)
    assert r.ok and r.said == "Screenshot saved"
    assert [(s.kind, s.value) for s in d.applied] == [("key", "win+printscreen")]
    assert "win+printscreen" in reflex.SAFE_KEYS
    assert key_codes("win+printscreen") == [0x5B, 0x2C]
    assert "screenshot" in instant.TOOL["parameters"]["properties"]["action"]["enum"]


@pytest.mark.parametrize("said", ["take a screenshot", "Screenshot.", "screenshot this", "capture the screen",
                                  "screenshot lo", "स्क्रीनशॉट ले लो", "સ્ક્રીનશોટ લો"])
def test_phrases(said):
    r = reflex.match(said)
    assert r is not None and r.action == "screenshot" and not _has_stop_word(said)


@pytest.mark.parametrize("said", ["take a screenshot and send it to priya", "take a screenshot of the chart in excel",
                                  "save a screenshot in my documents folder"])
def test_anything_more_goes_to_the_agent(said):
    r = reflex.match(said)
    assert r is None or r.action != "screenshot"


def test_not_done_on_half_heard_words():
    assert reflex.early("take a screenshot") is None


class FakeInput:
    pressed: list[str] = []

    def press(self, combo):
        FakeInput.pressed.append(combo)


def test_mac_saves_it_on_the_desktop(monkeypatch):
    from flitli.screen import portable

    FakeInput.pressed = []
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(portable, "Input", FakeInput)
    assert instant.do("screenshot").ok and FakeInput.pressed == ["cmd+shift+3"]


def test_linux_leaves_it_to_the_agent(monkeypatch):
    from flitli.screen import portable

    FakeInput.pressed = []
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(portable, "Input", FakeInput)
    assert not instant.do("screenshot").ok and FakeInput.pressed == []
