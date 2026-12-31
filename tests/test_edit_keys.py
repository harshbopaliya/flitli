"""Editing keys said in words: "undo", "redo", "save", "find on this page"
are one key press each, with no model call."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from flitli.screen import instant, reflex
from flitli.screen.instant import Win

from test_instant import ONE, FakeDesk

EDIT = {"undo": "ctrl+z", "redo": "ctrl+y", "save": "ctrl+s", "find": "ctrl+f"}


@pytest.mark.parametrize("action,key", sorted(EDIT.items()))
def test_each_is_one_safe_key_press_on_windows(action, key):
    d = FakeDesk(ONE, [Win(1, "Notepad", (0, 0, 800, 600))])
    r = instant.do(action, None, d)
    assert r.ok and r.said == instant.NAV_SAID[action]
    assert [(s.kind, s.value) for s in d.applied] == [("key", key)]
    assert key in reflex.SAFE_KEYS
    assert action in instant.TOOL["parameters"]["properties"]["action"]["enum"]


@pytest.mark.parametrize("said,action", [
    ("undo", "undo"), ("Undo.", "undo"), ("undo that", "undo"), ("redo", "redo"),
    ("save", "save"), ("save it", "save"), ("save the file", "save"), ("save my changes", "save"),
    ("find on this page", "find"), ("open find", "find"),
    ("undo karo", "undo"), ("अनडू करो", "undo"), ("save karo", "save"), ("सेव करो", "save"),
    ("અનડૂ કરો", "undo"), ("સેવ કરો", "save"),
])
def test_phrases(said, action):
    r = reflex.match(said)
    assert r is not None and r.kind == "instant" and r.action == action and r.target == ""


@pytest.mark.parametrize("said", [
    "save the file as report.docx", "save the report to my desktop", "find my resume", "find the invoice from amazon",
    "undo the last 3 changes", "copy it", "copy this file to downloads", "paste it", "select it",
])
def test_anything_more_goes_to_the_agent(said):
    r = reflex.match(said)
    assert r is None or r.action not in EDIT


def test_not_done_on_half_heard_words():
    for said in EDIT:
        assert reflex.early(said) is None


class FakeInput:
    pressed: list[str] = []

    def press(self, combo):
        FakeInput.pressed.append(combo)


@pytest.mark.parametrize("platform,action,key", [
    ("darwin", "undo", "cmd+z"), ("darwin", "redo", "cmd+shift+z"), ("darwin", "save", "cmd+s"), ("darwin", "find", "cmd+f"),
    ("linux", "undo", "ctrl+z"), ("linux", "redo", "ctrl+shift+z"), ("linux", "save", "ctrl+s"),
])
def test_mac_and_linux_keys(monkeypatch, platform, action, key):
    from flitli.screen import portable

    FakeInput.pressed = []
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(portable, "Input", FakeInput)
    r = instant.do(action)
    assert r.ok and FakeInput.pressed == [key]
