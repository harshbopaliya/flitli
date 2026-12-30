""""Where is Save?" circles the control with no model call (idea from BUA Dive's
"show me where")."""

from __future__ import annotations

import pytest

from flitli.config import load
from flitli.live import Live
from flitli.screen import reflex
from flitli.screen.elements import Element, Snapshot, find_named


@pytest.mark.parametrize("text,name", [
    ("Where is the Save button?", "save button"),
    ("show me where Report.pdf is", "report.pdf"),
    ("where can I find settings", "settings"),
    ("point to the save button", "save"),
    ("save kahan hai", "save"),
    ("सेव कहाँ है", "सेव"),
    ("save kya che", "save"),
    ("સેવ ક્યાં છે", "સેવ"),
])
def test_where_questions(text, name):
    assert reflex.where(text) == name
    r = reflex.match(text)
    assert r.kind == "where" and r.target == name
    assert reflex.early(text) is None  # never on the live text


@pytest.mark.parametrize("text", ["where are you", "where is it", "where is the nearest restaurant to my house in ahmedabad",
                                  "scroll down", "open notepad", ""])
def test_other_questions_are_not_pointing(text):
    assert reflex.where(text) == ""


def _snap(*names):
    items = [Element(i, "Button", n, (10 * i, 20, 60, 24)) for i, n in enumerate(names, 1)]
    return Snapshot("Report - Word", items)


def test_find_named_picks_the_one_control():
    snap = _snap("Save", "Save As", "Open")
    assert find_named(snap, "save").name == "Save"  # an exact name wins over "Save As"
    assert find_named(snap, "save button").name == "Save"
    assert find_named(snap, "open").name == "Open"
    assert find_named(snap, "print") is None
    assert find_named(_snap("Save draft", "Save copy"), "save") is None  # two fit: the agent decides
    assert find_named(None, "save") is None


def test_a_password_box_is_never_pointed_at_by_name():
    snap = Snapshot("Sign in", [Element(1, "Edit", "Password", (0, 0, 10, 10), password=True)])
    assert find_named(snap, "password") is None


@pytest.fixture
def live(tmp_path, monkeypatch):
    events = []
    lv = Live(load(None, provider="fake", stt="fake:"), events.append, speak=False, cwd=str(tmp_path), screen=True)
    return lv, events


def test_live_circles_it_with_no_model_call(live, monkeypatch):
    lv, events = live
    monkeypatch.setattr(lv, "_front_controls", lambda: _snap("Save", "Open"))
    assert lv._reflex("where is the save button?")
    guide = [e[1] for e in events if e[0] == "show" and e[1].get("kind") == "guide"]
    assert guide and guide[0]["box"] == (10, 20, 60, 24) and "Save" in guide[0]["why"]
    assert events[-1][:2] == ("state", "done")


def test_live_leaves_it_to_the_agent_when_nothing_or_several_fit(live, monkeypatch):
    lv, events = live
    monkeypatch.setattr(lv, "_front_controls", lambda: _snap("Save draft", "Save copy"))
    assert not lv._reflex("where is save?")
    monkeypatch.setattr(lv, "_front_controls", lambda: None)
    assert not lv._reflex("where is save?")
    assert not [e for e in events if e[0] == "show"]


def test_it_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(reflex, "LOCAL_WHERE", False)
    assert reflex.where("where is save?") == ""
